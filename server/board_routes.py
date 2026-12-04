"""Board listing, ownership, and HTTP editing endpoints."""

import json
from uuid import uuid4
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

from core import (KINDS, PRIMARY_ADMIN_ID, BoardCreate, BoardFavorite, BoardPatch,
                  BoardRename, LegacyImport, SESSION_COOKIE, actor_label,
                  board_can_edit, board_summary, board_visible, clean_items, content_of,
                  empty_content, folder_state, is_admin, profile_name,
                  viewer_id)
from folder_routes import broadcast_folders, change_folders
from presence import broadcast, broadcast_locks, persist_patch, presence
from runtime import app

router = APIRouter()


class EditingSettings(BaseModel):
    allowEditing: bool


class ParticipantEditing(BaseModel):
    editOverride: bool | None


@router.put("/api/boards/{board_id}/editing")
async def set_board_editing(board_id: str, body: EditingSettings, request: Request):
    owner = viewer_id(request)
    admin = is_admin(request.cookies.get(SESSION_COOKIE))
    revoked = []
    async with app.state.room_lock:
        async with app.state.pool.acquire() as connection:
            row = await connection.fetchrow("SELECT owner_id FROM boards WHERE id = $1", board_id)
            if row is None or not (admin or row["owner_id"] == owner):
                raise HTTPException(403, "Only administrators and the owner can change editing permissions")
            await connection.execute("UPDATE boards SET allow_editing = $2 WHERE id = $1", board_id, body.allowEditing)
        if not body.allowEditing:
            for member in app.state.rooms.get(board_id, {}).values():
                if member["role"] != "admin" and member["profileId"] != row["owner_id"] and member["editOverride"] is not True:
                    member["canEdit"] = False
                    revoked.append(member["id"])
                    for object_id, holder in list(app.state.locks.get(board_id, {}).items()):
                        if holder == member["id"]:
                            del app.state.locks[board_id][object_id]
    await presence(board_id)
    for participant_id in revoked:
        await broadcast(board_id, {"type": "cursor", "participantId": participant_id, "x": None, "y": None})
    await broadcast_locks(board_id)
    return {"allowEditing": body.allowEditing}


@router.put("/api/boards/{board_id}/participants/{public_id}/editing")
async def set_participant_editing(board_id: str, public_id: UUID, body: ParticipantEditing, request: Request):
    owner = viewer_id(request)
    admin = is_admin(request.cookies.get(SESSION_COOKIE))
    revoked = []
    async with app.state.room_lock:
        async with app.state.pool.acquire() as connection:
            board = await connection.fetchrow("SELECT owner_id, allow_editing FROM boards WHERE id = $1", board_id)
            if board is None or not (admin or board["owner_id"] == owner):
                raise HTTPException(403, "Only administrators and the owner can change editing permissions")
            target = await connection.fetchrow("""SELECT profile_id FROM board_participants
              WHERE board_id = $1 AND public_id = $2""", board_id, public_id)
            if target is None:
                raise HTTPException(404, "Participant not found")
            if target["profile_id"] == board["owner_id"]:
                raise HTTPException(403, "The owner always has editing access")
            await connection.execute("""UPDATE board_participants SET edit_override = $3
              WHERE board_id = $1 AND public_id = $2""", board_id, public_id, body.editOverride)
        for member in app.state.rooms.get(board_id, {}).values():
            if member["profileId"] != target["profile_id"]:
                continue
            member["editOverride"] = body.editOverride
            member["canEdit"] = board_can_edit(board, member["role"] == "admin", member["profileId"], body.editOverride)
            if not member["canEdit"]:
                revoked.append(member["id"])
                for object_id, holder in list(app.state.locks.get(board_id, {}).items()):
                    if holder == member["id"]:
                        del app.state.locks[board_id][object_id]
    await presence(board_id)
    for participant_id in revoked:
        await broadcast(board_id, {"type": "cursor", "participantId": participant_id, "x": None, "y": None})
    await broadcast_locks(board_id)
    return {"editOverride": body.editOverride}

@router.get("/api/boards")
async def list_boards(request: Request):
    admin = is_admin(request.cookies.get(SESSION_COOKIE))
    owner = viewer_id(request)
    async with app.state.pool.acquire() as connection:
        if admin:
            await connection.execute("""INSERT INTO board_user_state (owner_id, board_id, last_opened_at, favorite)
              SELECT $1, board_id, last_opened_at, favorite FROM board_user_state WHERE owner_id = $2
              ON CONFLICT (owner_id, board_id) DO NOTHING""", owner, PRIMARY_ADMIN_ID)
        rows = await connection.fetch("""SELECT boards.*, state.last_opened_at, state.favorite
          FROM boards LEFT JOIN board_user_state state ON state.board_id = boards.id AND state.owner_id = $1
          WHERE $2 OR boards.owner_id = $1 OR (boards.owner_id IS NULL
            AND (state.last_opened_at IS NOT NULL OR state.favorite))
          ORDER BY boards.created_at, boards.id""", owner, admin)
    return [board_summary(row, owner, row["favorite"] or False, row["last_opened_at"], admin) for row in rows]


@router.post("/api/boards", status_code=201)
async def create_board(body: BoardCreate, request: Request):
    admin = is_admin(request.cookies.get(SESSION_COOKIE))
    owner = viewer_id(request)
    if not body.name.strip():
        raise HTTPException(422, "Board name cannot be empty")
    if body.scope not in ("mine", "public"):
        raise HTTPException(422, "Invalid board scope")
    if not admin and body.scope != "mine":
        raise HTTPException(403, "Only administrators can create shared boards")
    if body.folderId and not admin:
        raise HTTPException(403, "Only administrators can assign folders")
    async with app.state.pool.acquire() as connection:
        async with connection.transaction():
            if not admin:
                await connection.execute("SELECT pg_advisory_xact_lock(hashtext($1))", owner)
                count = await connection.fetchval("SELECT count(*) FROM boards WHERE owner_id = $1", owner)
                if count >= 5:
                    raise HTTPException(409, "Можно создать не больше 5 личных досок")
            state = None
            if body.folderId:
                folder_row = await connection.fetchrow("SELECT content FROM public_folder_state WHERE id = 1 FOR UPDATE")
                state = folder_state(folder_row)
                if not any(item["id"] == body.folderId for item in state["folders"]):
                    raise HTTPException(404, "Folder not found")
            row = await connection.fetchrow("""INSERT INTO boards (id, name, content, owner_id)
              VALUES ($1, $2, $3::jsonb, $4) RETURNING *""", str(uuid4()), body.name.strip(),
                                             json.dumps(empty_content()), owner if body.scope == "mine" else None)
            if state is not None:
                state["boardFolders"][row["id"]] = [body.folderId]
                await connection.execute("UPDATE public_folder_state SET content = $1::jsonb WHERE id = 1",
                                         json.dumps(state))
    if body.folderId:
        await broadcast_folders()
    return board_summary(row, owner, admin=admin)


@router.get("/api/boards/{board_id}")
async def get_board(board_id: str, request: Request):
    admin = is_admin(request.cookies.get(SESSION_COOKIE))
    owner = viewer_id(request)
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow("SELECT * FROM boards WHERE id = $1", board_id)
        if row is None or not board_visible(row, admin, owner):
            raise HTTPException(404, "Board not found")
        await connection.execute("""INSERT INTO board_user_state (owner_id, board_id, last_opened_at)
          VALUES ($1, $2, now()) ON CONFLICT (owner_id, board_id)
          DO UPDATE SET last_opened_at = EXCLUDED.last_opened_at""", owner, board_id)
    async with app.state.pool.acquire() as connection:
        edit_override = await connection.fetchval("""SELECT edit_override FROM board_participants
          WHERE board_id = $1 AND profile_id = $2""", board_id, owner)
    return {**board_summary(row, owner, admin=admin), "revision": row["revision"], "content": content_of(row),
            "allowEditing": row["allow_editing"], "canEdit": board_can_edit(row, admin, owner, edit_override),
            "canManage": admin or row["owner_id"] == owner}


@router.put("/api/boards/{board_id}/favorite")
async def set_board_favorite(board_id: str, body: BoardFavorite, request: Request):
    owner = viewer_id(request)
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow("SELECT owner_id FROM boards WHERE id = $1", board_id)
        if row is None or not board_visible(row, is_admin(request.cookies.get(SESSION_COOKIE)), owner):
            raise HTTPException(404, "Board not found")
        await connection.execute("""INSERT INTO board_user_state (owner_id, board_id, favorite)
          VALUES ($1, $2, $3) ON CONFLICT (owner_id, board_id)
          DO UPDATE SET favorite = EXCLUDED.favorite""", owner, board_id, body.favorite)
    return {"favorite": body.favorite}


@router.delete("/api/boards/{board_id}/recent", status_code=204)
async def remove_recent_board(board_id: str, request: Request):
    owner = viewer_id(request)
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow("SELECT owner_id FROM boards WHERE id = $1", board_id)
        if row is None or not board_visible(row, is_admin(request.cookies.get(SESSION_COOKIE)), owner):
            raise HTTPException(404, "Board not found")
        await connection.execute("""UPDATE board_user_state SET last_opened_at = NULL
          WHERE owner_id = $1 AND board_id = $2""", owner, board_id)
        await connection.execute("""DELETE FROM board_user_state WHERE owner_id = $1 AND board_id = $2
          AND last_opened_at IS NULL AND favorite = false""", owner, board_id)


@router.post("/api/boards/{board_id}/import-legacy")
async def import_legacy(board_id: str, body: LegacyImport, request: Request):
    content = body.content
    if content.get("version") != 1 or any(not isinstance(content.get(kind), list) for kind in KINDS):
        raise HTTPException(422, "Invalid legacy board")
    if any(any(not isinstance(item, dict) or not isinstance(item.get("id"), str)
               for item in content[kind]) for kind in KINDS):
        raise HTTPException(422, "Invalid legacy objects")
    if not isinstance(content.get("layerOrder", []), list) or not isinstance(content.get("preview", ""), str):
        raise HTTPException(422, "Invalid legacy board")
    content = {"version": 1, **{kind: content[kind] for kind in KINDS},
               "layerOrder": content.get("layerOrder", []), "preview": content.get("preview", "")}
    for kind in KINDS:
        content[kind] = clean_items(kind, content[kind])
    async with app.state.pool.acquire() as connection:
        async with connection.transaction():
            row = await connection.fetchrow("SELECT content, revision, owner_id, allow_editing FROM boards WHERE id = $1 FOR UPDATE", board_id)
            if row is None or not board_visible(row, is_admin(request.cookies.get(SESSION_COOKIE)), viewer_id(request)):
                raise HTTPException(404, "Board not found")
            edit_override = await connection.fetchval("""SELECT edit_override FROM board_participants
              WHERE board_id = $1 AND profile_id = $2""", board_id, viewer_id(request))
            if not board_can_edit(row, is_admin(request.cookies.get(SESSION_COOKIE)), viewer_id(request), edit_override):
                raise HTTPException(403, "У вас нет права редактировать эту доску")
            existing = content_of(row)
            if row["revision"] or any(existing.get(kind) for kind in KINDS):
                return {"imported": False}
            await connection.execute("""UPDATE boards SET content = $2::jsonb, revision = 1,
              updated_at = now() WHERE id = $1""", board_id, json.dumps(content))
    await broadcast(board_id, {"type": "snapshot", "revision": 1, "content": content})
    return {"imported": True}


@router.patch("/api/boards/{board_id}")
async def rename_board(board_id: str, body: BoardRename, request: Request):
    if not body.name.strip():
        raise HTTPException(422, "Board name cannot be empty")
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow("""UPDATE boards SET name = $2, updated_at = now()
          WHERE id = $1 AND ($3 OR owner_id = $4) RETURNING *""",
                                        board_id, body.name.strip(), is_admin(request.cookies.get(SESSION_COOKIE)),
                                        viewer_id(request))
    if row is None:
        raise HTTPException(404, "Board not found")
    return board_summary(row, viewer_id(request), admin=is_admin(request.cookies.get(SESSION_COOKIE)))


@router.delete("/api/boards/{board_id}", status_code=204)
async def delete_board(board_id: str, request: Request):
    async with app.state.pool.acquire() as connection:
        deleted = await connection.fetchval("""DELETE FROM boards WHERE id = $1
          AND ($2 OR owner_id = $3) RETURNING id""", board_id,
          is_admin(request.cookies.get(SESSION_COOKIE)), viewer_id(request))
    if deleted is None:
        raise HTTPException(404, "Board not found")
    async def remove_folder_assignments(state, connection):
        state["boardFolders"].pop(board_id, None)
    await change_folders(remove_folder_assignments)
    await broadcast(board_id, {"type": "deleted"})


@router.post("/api/boards/{board_id}/patch")
async def patch_board(board_id: str, patch: BoardPatch,
                      request: Request, session_token: str | None = Header(default=None, alias="X-Board-Session")):
    member = next((member for member in app.state.rooms.get(board_id, {}).values()
                   if member["token"] == session_token), None)
    if member is None:
        raise HTTPException(403, "Connect to the board before editing")
    if member["profileId"] != viewer_id(request):
        raise HTTPException(403, "Board session belongs to another user")
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow("SELECT owner_id FROM boards WHERE id = $1", board_id)
    if row is None or not board_visible(row, is_admin(request.cookies.get(SESSION_COOKIE)), viewer_id(request)):
        raise HTTPException(404, "Board not found")
    return await persist_patch(board_id, patch, member, actor_label(request.state.guest_id),
                               is_admin(request.cookies.get(SESSION_COOKIE)))


@router.post("/api/boards/{board_id}/profile")
async def refresh_board_profile(board_id: str, request: Request,
                                session_token: str | None = Header(default=None, alias="X-Board-Session")):
    admin = is_admin(request.cookies.get(SESSION_COOKIE))
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow("SELECT owner_id FROM boards WHERE id = $1", board_id)
    if row is None or not board_visible(row, admin, viewer_id(request)):
        raise HTTPException(404, "Board not found")
    async with app.state.room_lock:
        members = app.state.rooms.get(board_id, {}).values()
        member = next((item for item in members if item["token"] == session_token), None)
        if member is None:
            raise HTTPException(403, "Connect to the board before updating profile")
        if member["profileId"] != viewer_id(request):
            raise HTTPException(403, "Board session belongs to another user")
        role = "admin" if admin else "guest"
        name = profile_name(request.state.guest_id)
        for item in app.state.rooms.get(board_id, {}).values():
            if item["profileId"] == member["profileId"]:
                item["role"] = role
                item["name"] = name
                item["adminCookie"] = request.cookies.get(SESSION_COOKIE) if admin else None
    async with app.state.pool.acquire() as connection:
        await connection.execute("""UPDATE board_participants SET name = $3, role = $4
          WHERE board_id = $1 AND profile_id = $2""", board_id, member["profileId"], name, role)
    await presence(board_id)
    return {"role": member["role"]}
