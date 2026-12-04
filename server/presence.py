"""Board presence, object locks, and WebSocket editing."""

import hashlib
import json
import math
import secrets
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from core import (GUEST_COOKIE, MAX_MESSAGE_BYTES, PRIMARY_ADMIN_ID, PRIMARY_ADMIN_NAME,
                  SESSION_COOKIE, BoardPatch,
                  actor_label, apply_patch, board_can_edit, board_visible, check_patch_locks,
                  clean_items, content_of, guest_id, is_admin, participant_color,
                  participant_color_for_profile,
                  profile_name, stamp_object_meta, validate_patch)
from runtime import app

router = APIRouter()

async def broadcast(board_id: str, payload: dict, exclude: WebSocket | None = None):
    room = app.state.rooms.get(board_id, {})
    for socket in list(room):
        if socket is exclude:
            continue
        try:
            await socket.send_json(payload)
        except (RuntimeError, OSError, WebSocketDisconnect):
            pass


async def presence(board_id: str):
    members = list(app.state.rooms.get(board_id, {}).values())
    active_profiles = {member["profileId"] for member in members}
    async with app.state.pool.acquire() as connection:
        board = await connection.fetchrow("SELECT owner_id, allow_editing FROM boards WHERE id = $1", board_id)
        previous = await connection.fetch("""SELECT profile_id, public_id, edit_override, name, color, role FROM board_participants
          WHERE board_id = $1 ORDER BY last_seen_at DESC""", board_id)
    if board is None:
        return
    owner_id = board["owner_id"] if board else None
    for member in members:
        member["canEdit"] = board_can_edit(board, member["role"] == "admin", member["profileId"], member["editOverride"])
    participants = [{**{key: member[key] for key in ("id", "name", "color", "role")},
                     "publicId": member["publicId"], "editOverride": member["editOverride"],
                     "canEdit": member["canEdit"],
                     "online": True, "owner": member["profileId"] == owner_id} for member in members]
    offline = [{"id": f"offline:{hashlib.sha256(row['profile_id'].encode()).hexdigest()[:16]}",
                "name": row["name"], "color": row["color"], "role": row["role"],
                "publicId": str(row["public_id"]), "editOverride": row["edit_override"],
                "canEdit": board_can_edit(board, row["role"] == "admin", row["profile_id"], row["edit_override"]),
                "online": False, "owner": row["profile_id"] == owner_id}
               for row in previous if row["profile_id"] not in active_profiles]
    if owner_id and owner_id not in active_profiles and not any(row["profile_id"] == owner_id for row in previous):
        offline.append({"id": f"offline:{hashlib.sha256(owner_id.encode()).hexdigest()[:16]}",
                        "name": PRIMARY_ADMIN_NAME if owner_id == PRIMARY_ADMIN_ID
                        else profile_name(owner_id.removeprefix("guest:")),
                        "color": participant_color([*members, *previous]),
                        "role": "admin" if owner_id == PRIMARY_ADMIN_ID else "guest",
                        "online": False, "owner": True, "canEdit": True})
    participants.extend(sorted(offline, key=lambda member: not member["owner"]))
    await broadcast(board_id, {"type": "presence", "participants": participants})
    for socket, member in list(app.state.rooms.get(board_id, {}).items()):
        try:
            await socket.send_json({"type": "permissions", "allowEditing": board["allow_editing"],
                                    "canEdit": board_can_edit(board, member["role"] == "admin",
                                                              member["profileId"], member["editOverride"]),
                                    "canManage": member["role"] == "admin" or member["profileId"] == owner_id})
        except (RuntimeError, OSError, WebSocketDisconnect):
            pass


def lock_snapshot(board_id: str):
    members = {member["id"]: member for member in app.state.rooms.get(board_id, {}).values()}
    return [{"objectId": object_id, "participantId": owner_id, "color": members[owner_id]["color"]}
            for object_id, owner_id in app.state.locks.get(board_id, {}).items() if owner_id in members]


async def broadcast_locks(board_id: str):
    await broadcast(board_id, {"type": "locks", "locks": lock_snapshot(board_id)})


async def set_selection(board_id: str, participant_id: str, ids: list[str]):
    async with app.state.room_lock:
        locks = app.state.locks.setdefault(board_id, {})
        conflict = next((object_id for object_id in ids
                         if locks.get(object_id) not in (None, participant_id)), None)
        for object_id in list(locks):
            if locks[object_id] == participant_id and (conflict or object_id not in ids):
                del locks[object_id]
        if not conflict:
            for object_id in ids:
                locks[object_id] = participant_id
    await broadcast_locks(board_id)
    return conflict


async def persist_patch(board_id: str, patch: BoardPatch, sender: dict, actor_name: str, admin: bool):
    validate_patch(patch)
    patch.changes = {kind: clean_items(kind, items) for kind, items in patch.changes.items()}
    async with app.state.room_lock:
        async with app.state.pool.acquire() as connection:
            async with connection.transaction():
                current = await connection.fetchrow("SELECT content, revision, owner_id, allow_editing FROM boards WHERE id = $1 FOR UPDATE", board_id)
                if current is None:
                    raise HTTPException(404, "Board not found")
                if not board_can_edit(current, admin, sender["profileId"], sender["editOverride"]):
                    raise HTTPException(403, "У вас нет права редактировать эту доску")
                previous = content_of(current)
                now = datetime.now(timezone.utc).isoformat()
                stamp_object_meta(previous, patch, actor_name, now)
                removed = {object_id for ids in patch.removed.values() for object_id in ids}
                locks = app.state.locks.get(board_id, {})
                check_patch_locks(previous, patch, locks, sender["id"])
                content = apply_patch(previous, patch)
                revision = current["revision"] + 1
                await connection.execute("""UPDATE boards SET content = $2::jsonb, revision = $3,
                  updated_at = now() WHERE id = $1""", board_id, json.dumps(content), revision)
                released = False
                for object_id in removed:
                    if app.state.locks.get(board_id, {}).pop(object_id, None):
                        released = True
    await broadcast(board_id, {"type": "patch", "patch": patch.model_dump(exclude_none=True),
                               "revision": revision, "senderId": sender["id"]})
    if released:
        await broadcast_locks(board_id)
    return {"revision": revision}


@router.websocket("/api/boards/{board_id}/ws")
async def board_socket(websocket: WebSocket, board_id: str):
    await websocket.accept()
    admin = is_admin(websocket.cookies.get(SESSION_COOKIE))
    browser_id = guest_id(websocket.cookies.get(GUEST_COOKIE))
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow("SELECT * FROM boards WHERE id = $1", board_id)
    if browser_id is None or row is None or not board_visible(row, admin, f"guest:{browser_id}"):
        await websocket.close(code=4404)
        return
    profile_id = f"guest:{browser_id}"
    async with app.state.room_lock:
        room = app.state.rooms.setdefault(board_id, {})
        name = profile_name(browser_id)
        role = "admin" if admin else "guest"
        async with app.state.pool.acquire() as connection:
            stored = await connection.fetch("""SELECT profile_id, color FROM board_participants
              WHERE board_id = $1""", board_id)
            color = participant_color_for_profile(profile_id, stored)
            profile = await connection.fetchrow("""INSERT INTO board_participants
              (board_id, profile_id, name, color, role) VALUES ($1, $2, $3, $4, $5)
              ON CONFLICT (board_id, profile_id) DO UPDATE SET
                name = EXCLUDED.name, color = EXCLUDED.color,
                role = EXCLUDED.role, last_seen_at = now()
              RETURNING color, public_id, edit_override""", board_id, profile_id, name, color, role)
        for existing in room.values():
            if existing["profileId"] == profile_id:
                existing["color"] = profile["color"]
        participant = {"id": str(uuid4()), "profileId": profile_id, "name": name,
                       "role": role, "color": profile["color"], "publicId": str(profile["public_id"]),
                       "editOverride": profile["edit_override"], "token": secrets.token_urlsafe(32),
                       "adminCookie": websocket.cookies.get(SESSION_COOKIE) if admin else None}
        room[websocket] = participant
    try:
        await websocket.send_json({"type": "snapshot", "revision": row["revision"], "content": content_of(row),
                                   "participantId": participant["id"], "sessionToken": participant["token"]})
        await presence(board_id)
        await broadcast_locks(board_id)
        while True:
            raw = await websocket.receive_text()
            if len(raw.encode("utf-8")) > MAX_MESSAGE_BYTES:
                await websocket.close(code=1009)
                return
            try:
                message = json.loads(raw)
                if participant["role"] == "admin" and not is_admin(participant.get("adminCookie")):
                    participant["role"] = "guest"
                    participant["adminCookie"] = None
                    async with app.state.pool.acquire() as connection:
                        await connection.execute("""UPDATE board_participants SET role = 'guest'
                          WHERE board_id = $1 AND profile_id = $2""", board_id, profile_id)
                    await presence(board_id)
                if message.get("type") == "profile":
                    continue
                if message.get("type") == "cursor":
                    if not participant["canEdit"]:
                        continue
                    x, y = message.get("x"), message.get("y")
                    if (x is None and y is None) or (isinstance(x, (int, float)) and isinstance(y, (int, float))
                      and math.isfinite(x) and math.isfinite(y) and 0 <= x <= 7680 and 0 <= y <= 4320):
                        await broadcast(board_id, {"type": "cursor", "participantId": participant["id"],
                                                   "x": x, "y": y}, exclude=websocket)
                    continue
                if message.get("type") == "selection":
                    if not participant["canEdit"]:
                        await websocket.send_json({"type": "error", "message": "Доска доступна только для просмотра"})
                        continue
                    ids = message.get("ids")
                    if not isinstance(ids, list) or len(ids) > 100 or any(
                      not isinstance(object_id, str) or not object_id or len(object_id) > 100 for object_id in ids):
                        await websocket.send_json({"type": "error", "message": "Некорректное выделение"})
                        continue
                    ids = list(dict.fromkeys(ids))
                    conflict = await set_selection(board_id, participant["id"], ids)
                    await websocket.send_json({"type": "selection-result", "ids": ids,
                                               "requestId": message.get("requestId"), "granted": conflict is None,
                                               "conflictId": conflict})
                    continue
                if message.get("type") != "patch":
                    continue
                patch = BoardPatch.model_validate(message.get("patch"))
                validate_patch(patch)
            except (ValueError, HTTPException, AttributeError):
                await websocket.send_json({"type": "error", "message": "Некорректное изменение доски"})
                continue
            try:
                await persist_patch(board_id, patch, participant,
                                    actor_label(guest_id(websocket.cookies.get(GUEST_COOKIE))),
                                    is_admin(participant.get("adminCookie")))
            except HTTPException as error:
                if error.status_code == 404:
                    await websocket.send_json({"type": "deleted"})
                    return
                await websocket.send_json({"type": "error", "message": error.detail})
    except WebSocketDisconnect:
        pass
    finally:
        async with app.state.room_lock:
            room = app.state.rooms.get(board_id)
            if room:
                room.pop(websocket, None)
                if not room:
                    app.state.rooms.pop(board_id, None)
            still_online = any(item["profileId"] == participant["profileId"]
                               for item in app.state.rooms.get(board_id, {}).values())
            locks = app.state.locks.get(board_id, {})
            for object_id in list(locks):
                if locks[object_id] == participant["id"]:
                    del locks[object_id]
            if not locks:
                app.state.locks.pop(board_id, None)
        if not still_online:
            async with app.state.pool.acquire() as connection:
                await connection.execute("""UPDATE board_participants SET last_seen_at = now()
                  WHERE board_id = $1 AND profile_id = $2""", board_id, participant["profileId"])
        await presence(board_id)
        await broadcast_locks(board_id)
