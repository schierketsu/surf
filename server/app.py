"""Shared public boards and presence. Run one API worker per deployment."""

import asyncio
import hashlib
import hmac
import json
import math
import os
import secrets
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4
from urllib.parse import quote

import asyncpg
import bleach
import httpx
from bleach.css_sanitizer import CSSSanitizer
from fastapi import FastAPI, File, Header, HTTPException, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

DATABASE_URL = os.getenv("DATABASE_URL") or (
    f"postgresql://{quote(os.getenv('POSTGRES_USER', 'doska'), safe='')}:"
    f"{quote(os.getenv('POSTGRES_PASSWORD', 'doska-local'), safe='')}@"
    f"{os.getenv('POSTGRES_HOST', 'localhost')}:5432/{quote(os.getenv('POSTGRES_DB', 'doska'), safe='')}")
KINDS = ("texts", "stickers", "tables", "drawings", "images", "arrows")
MAX_MESSAGE_BYTES = 32 * 1024 * 1024
SESSION_SECRET = os.getenv("SESSION_SECRET") or secrets.token_urlsafe(32)
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
SESSION_COOKIE = "surf_session"
SESSION_LIFETIME = 7 * 24 * 60 * 60
GOTENBERG_URL = os.getenv("GOTENBERG_URL", "http://gotenberg:3000").rstrip("/")
MAX_OFFICE_BYTES = 10 * 1024 * 1024
MAX_CONVERTED_PDF_BYTES = 32 * 1024 * 1024
OFFICE_TYPES = {
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
# Same ten accent colors as TEXT_COLORS in the drawing palette. Dark and white are excluded.
PARTICIPANT_COLORS = (
    "#0057FF", "#00C853", "#7C3AED", "#FFC400", "#FF3366",
    "#FF6D00", "#E60023", "#00AFAF", "#D500F9", "#84CC16",
)
HTML_TAGS = ["b", "strong", "i", "em", "u", "s", "strike", "span", "div", "p", "br", "font"]
HTML_ATTRIBUTES = {"span": ["style"], "div": ["style"], "p": ["style"], "font": ["color"]}
CSS = CSSSanitizer(allowed_css_properties=["color", "background-color", "font-size", "font-family",
                                           "font-weight", "font-style", "text-decoration", "text-align"])


def clean_html(value):
    return bleach.clean(value, tags=HTML_TAGS, attributes=HTML_ATTRIBUTES, css_sanitizer=CSS, strip=True)


def clean_items(kind: str, items: list[dict]):
    if kind not in ("texts", "stickers"):
        return items
    return [{**item, "html": clean_html(item["html"])} if isinstance(item.get("html"), str) else item
            for item in items]


def empty_content():
    return {"version": 1, **{kind: [] for kind in KINDS}, "layerOrder": [], "preview": ""}


class BoardCreate(BaseModel):
    name: str = Field(min_length=1, max_length=10)
    scope: str = "public"
    folderId: str | None = None


class BoardRename(BaseModel):
    name: str = Field(min_length=1, max_length=10)


class BoardPatch(BaseModel):
    changes: dict[str, list[dict]] = Field(default_factory=dict)
    removed: dict[str, list[str]] = Field(default_factory=dict)
    layerOrder: list[str] | None = None
    preview: str | None = None


class LegacyImport(BaseModel):
    content: dict


class FolderWrite(BaseModel):
    name: str = Field(min_length=1, max_length=12)
    color: str


class FolderLegacyImport(BaseModel):
    folders: list[dict]
    boardFolders: dict[str, list[str]]


def is_admin(cookie: str | None):
    if not cookie or not SESSION_SECRET:
        return False
    try:
        expiry_text, signature = cookie.split(".", 1)
        expiry = int(expiry_text)
    except (ValueError, TypeError):
        return False
    if expiry < time.time():
        return False
    expected = hmac.new(SESSION_SECRET.encode(), f"admin:{expiry}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def require_admin(request: Request):
    if not is_admin(request.cookies.get(SESSION_COOKIE)):
        raise HTTPException(403, "Administrator access required")


def board_visible(row, admin: bool):
    return row["owner_id"] is None or admin


def empty_folders():
    return {"folders": [], "boardFolders": {}}


def check_folder(name: str, color: str):
    name = name.strip()
    if not name or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise HTTPException(422, "Invalid folder")
    return name, color.upper()


def folder_state(row):
    value = row["content"]
    return json.loads(value) if isinstance(value, str) else value


def validate_patch(patch: BoardPatch):
    for kind, items in patch.changes.items():
        if kind not in KINDS or not isinstance(items, list):
            raise HTTPException(422, "Invalid object kind")
        if len(items) > 1000 or any(not isinstance(item.get("id"), str) or not item["id"] or len(item["id"]) > 100 for item in items):
            raise HTTPException(422, "Invalid object")
        if kind in ("texts", "stickers") and any("html" in item and not isinstance(item["html"], str) for item in items):
            raise HTTPException(422, "Invalid HTML")
    for kind, ids in patch.removed.items():
        if kind not in KINDS or not isinstance(ids, list) or any(not isinstance(item, str) for item in ids):
            raise HTTPException(422, "Invalid removed objects")
    if patch.layerOrder is not None and (len(patch.layerOrder) > 10000 or any(not isinstance(item, str) for item in patch.layerOrder)):
        raise HTTPException(422, "Invalid layer order")


def apply_patch(content: dict, patch: BoardPatch):
    content = {**empty_content(), **content}
    for kind in KINDS:
        removed = set(patch.removed.get(kind, []))
        updates = {item["id"]: item for item in clean_items(kind, patch.changes.get(kind, []))}
        current = [updates.pop(item["id"], item) for item in content[kind] if item.get("id") not in removed]
        content[kind] = current + list(updates.values())
    if patch.layerOrder is not None:
        content["layerOrder"] = patch.layerOrder
    if patch.preview is not None:
        content["preview"] = patch.preview
    return content


def check_patch_locks(content: dict, patch: BoardPatch, locks: dict[str, str], sender_id: str):
    existing = {item["id"] for kind in KINDS for item in content.get(kind, [])}
    changed = {item["id"] for items in patch.changes.values() for item in items}
    removed = {object_id for ids in patch.removed.values() for object_id in ids}
    affected = (changed | removed) & existing
    if any(locks.get(object_id) not in (None, sender_id) for object_id in affected):
        raise HTTPException(423, "Object is locked by another participant")


def content_of(row):
    value = row["content"]
    return json.loads(value) if isinstance(value, str) else value


def participant_color(members):
    counts = {color: 0 for color in PARTICIPANT_COLORS}
    for member in members:
        if member["color"] in counts:
            counts[member["color"]] += 1
    return min(PARTICIPANT_COLORS, key=lambda color: counts[color])


def board_summary(row):
    return {"id": row["id"], "name": row["name"], "createdAt": row["created_at"].isoformat(),
            "updatedAt": row["updated_at"].isoformat(), "preview": content_of(row).get("preview", ""),
            "scope": "mine" if row["owner_id"] else "public"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=10)
    app.state.rooms = {}
    app.state.locks = {}
    app.state.room_lock = asyncio.Lock()
    app.state.folder_sockets = set()
    async with app.state.pool.acquire() as connection:
        await connection.execute("""CREATE TABLE IF NOT EXISTS boards (
          id text PRIMARY KEY, name text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(), revision bigint NOT NULL DEFAULT 0,
          content jsonb NOT NULL, owner_id text)""")
        await connection.execute("ALTER TABLE boards ADD COLUMN IF NOT EXISTS owner_id text")
        await connection.execute("CREATE TABLE IF NOT EXISTS app_meta (key text PRIMARY KEY)")
        await connection.execute("""CREATE TABLE IF NOT EXISTS public_folder_state (
          id integer PRIMARY KEY CHECK (id = 1), content jsonb NOT NULL)""")
        await connection.execute("INSERT INTO public_folder_state (id, content) VALUES (1, $1::jsonb) ON CONFLICT DO NOTHING",
                                 json.dumps(empty_folders()))
        seeded = await connection.fetchval("SELECT key FROM app_meta WHERE key = 'initial_boards_seeded'")
        if not seeded:
            for board_id, name in (("id1", "Шаблон"), ("id2", "Шаблон 2")):
                await connection.execute("""INSERT INTO boards (id, name, content)
                  VALUES ($1, $2, $3::jsonb) ON CONFLICT (id) DO NOTHING""",
                  board_id, name, json.dumps(empty_content()))
            await connection.execute("INSERT INTO app_meta (key) VALUES ('initial_boards_seeded')")
    yield
    await app.state.pool.close()


app = FastAPI(title="Доска API", lifespan=lifespan)


@app.get("/api/health")
async def health():
    async with app.state.pool.acquire() as connection:
        await connection.fetchval("SELECT 1")
    return {"ok": True}


@app.post("/api/documents/convert")
async def convert_office_document(file: UploadFile = File(...)):
    filename = Path((file.filename or "").replace("\\", "/")).name
    extension = Path(filename).suffix.lower()
    if extension not in OFFICE_TYPES:
        raise HTTPException(422, "Поддерживаются только файлы Word (.doc, .docx) и PowerPoint (.ppt, .pptx)")
    content = await file.read(MAX_OFFICE_BYTES + 1)
    await file.close()
    if len(content) > MAX_OFFICE_BYTES:
        raise HTTPException(413, "Файл больше 10 МБ")
    if not content:
        raise HTTPException(422, "Файл пуст")
    if extension in (".docx", ".pptx") and not content.startswith(b"PK"):
        raise HTTPException(422, "Некорректный файл Office")

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(65, connect=5)) as client:
            async with client.stream("POST", f"{GOTENBERG_URL}/forms/libreoffice/convert",
                                     files={"files": (filename, content, OFFICE_TYPES[extension])}) as result:
                if result.status_code != 200:
                    if result.status_code in (400, 422):
                        raise HTTPException(422, "Не удалось преобразовать документ. Проверьте файл")
                    if result.status_code == 413:
                        raise HTTPException(413, "Файл слишком большой для конвертации")
                    raise HTTPException(502, "Сервис конвертации временно недоступен")
                chunks = []
                size = 0
                async for chunk in result.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_CONVERTED_PDF_BYTES:
                        raise HTTPException(413, "Полученный PDF больше 32 МБ")
                    chunks.append(chunk)
    except httpx.TimeoutException as error:
        raise HTTPException(504, "Превышено время конвертации документа") from error
    except httpx.RequestError as error:
        raise HTTPException(502, "Сервис конвертации временно недоступен") from error
    pdf = b"".join(chunks)
    if not pdf.startswith(b"%PDF-"):
        raise HTTPException(502, "Сервис конвертации вернул некорректный PDF")
    return Response(content=pdf, media_type="application/pdf")


@app.get("/api/auth/me")
async def auth_me(request: Request):
    return {"authenticated": is_admin(request.cookies.get(SESSION_COOKIE)), "name": "Саламон М."}


@app.post("/api/auth/login")
async def auth_login(response: Response):
    expiry = int(time.time()) + SESSION_LIFETIME
    signature = hmac.new(SESSION_SECRET.encode(), f"admin:{expiry}".encode(), hashlib.sha256).hexdigest()
    response.set_cookie(SESSION_COOKIE, f"{expiry}.{signature}", max_age=SESSION_LIFETIME,
                        httponly=True, secure=COOKIE_SECURE, samesite="strict")
    return {"authenticated": True, "name": "Саламон М."}


@app.post("/api/auth/logout")
async def auth_logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, samesite="strict", secure=COOKIE_SECURE)
    return {"authenticated": False}


@app.get("/api/folders")
async def list_folders():
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow("SELECT content FROM public_folder_state WHERE id = 1")
    return folder_state(row)


async def broadcast_folders():
    for socket in list(app.state.folder_sockets):
        try:
            await socket.send_json({"type": "folders-changed"})
        except (RuntimeError, OSError, WebSocketDisconnect):
            app.state.folder_sockets.discard(socket)


async def change_folders(change):
    async with app.state.pool.acquire() as connection:
        async with connection.transaction():
            row = await connection.fetchrow("SELECT content FROM public_folder_state WHERE id = 1 FOR UPDATE")
            state = folder_state(row)
            result = await change(state, connection)
            await connection.execute("UPDATE public_folder_state SET content = $1::jsonb WHERE id = 1",
                                     json.dumps(state))
    await broadcast_folders()
    return result


@app.post("/api/folders", status_code=201)
async def create_folder(body: FolderWrite):
    name, color = check_folder(body.name, body.color)

    async def change(state, connection):
        if len(state["folders"]) >= 5 or any(item["color"].upper() == color for item in state["folders"]):
            raise HTTPException(409, "Folder limit or color already used")
        folder = {"id": str(uuid4()), "name": name, "color": color, "scope": "public"}
        state["folders"].insert(0, folder)
        return folder

    return await change_folders(change)


@app.patch("/api/folders/{folder_id}")
async def edit_folder(folder_id: str, body: FolderWrite):
    name, color = check_folder(body.name, body.color)

    async def change(state, connection):
        folder = next((item for item in state["folders"] if item["id"] == folder_id), None)
        if folder is None:
            raise HTTPException(404, "Folder not found")
        if any(item["id"] != folder_id and item["color"].upper() == color for item in state["folders"]):
            raise HTTPException(409, "Color already used")
        folder.update(name=name, color=color)
        return folder

    return await change_folders(change)


@app.delete("/api/folders/{folder_id}", status_code=204)
async def delete_folder(folder_id: str):
    async def change(state, connection):
        if not any(item["id"] == folder_id for item in state["folders"]):
            raise HTTPException(404, "Folder not found")
        state["folders"] = [item for item in state["folders"] if item["id"] != folder_id]
        state["boardFolders"] = {board_id: [item for item in ids if item != folder_id]
                                 for board_id, ids in state["boardFolders"].items()}

    await change_folders(change)


@app.post("/api/boards/{board_id}/folders/{folder_id}")
async def toggle_board_folder(board_id: str, folder_id: str):
    async def change(state, connection):
        if not await connection.fetchval("SELECT 1 FROM boards WHERE id = $1 AND owner_id IS NULL", board_id):
            raise HTTPException(404, "Board not found")
        if not any(item["id"] == folder_id for item in state["folders"]):
            raise HTTPException(404, "Folder not found")
        ids = state["boardFolders"].get(board_id, [])
        state["boardFolders"][board_id] = [item for item in ids if item != folder_id] if folder_id in ids else [*ids, folder_id]
        return {"assigned": folder_id in state["boardFolders"][board_id]}

    return await change_folders(change)


@app.post("/api/folders/import-legacy")
async def import_legacy_folders(body: FolderLegacyImport, request: Request):
    require_admin(request)
    async def change(state, connection):
        if state["folders"]:
            return {"imported": False}
        folders = []
        colors = set()
        id_map = {}
        for item in body.folders[:5]:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not isinstance(item.get("color"), str):
                continue
            try:
                name, color = check_folder(item["name"][:12], item["color"])
            except HTTPException:
                continue
            if color in colors:
                continue
            colors.add(color)
            folder = {"id": str(uuid4()), "name": name, "color": color, "scope": "public"}
            folders.append(folder)
            if isinstance(item.get("id"), str):
                id_map[item["id"]] = folder["id"]
        if not folders:
            return {"imported": False}
        known_boards = {row["id"] for row in await connection.fetch("SELECT id FROM boards")}
        state["folders"] = folders
        state["boardFolders"] = {board_id: list(dict.fromkeys(id_map[item] for item in ids if item in id_map))
                                 for board_id, ids in body.boardFolders.items() if board_id in known_boards}
        return {"imported": True}

    return await change_folders(change)


@app.websocket("/api/folders/ws")
async def folders_socket(websocket: WebSocket):
    await websocket.accept()
    app.state.folder_sockets.add(websocket)
    try:
        await websocket.send_json({"type": "folders-changed"})
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        app.state.folder_sockets.discard(websocket)


@app.get("/api/boards")
async def list_boards(request: Request):
    admin = is_admin(request.cookies.get(SESSION_COOKIE))
    async with app.state.pool.acquire() as connection:
        rows = await connection.fetch("SELECT * FROM boards WHERE owner_id IS NULL OR $1 ORDER BY created_at, id", admin)
    return [board_summary(row) for row in rows]


@app.post("/api/boards", status_code=201)
async def create_board(body: BoardCreate, request: Request):
    require_admin(request)
    if not body.name.strip():
        raise HTTPException(422, "Board name cannot be empty")
    if body.scope not in ("mine", "public"):
        raise HTTPException(422, "Invalid board scope")
    if body.folderId and body.scope != "public":
        raise HTTPException(422, "A private board cannot use a public folder")
    async with app.state.pool.acquire() as connection:
        async with connection.transaction():
            state = None
            if body.folderId:
                folder_row = await connection.fetchrow("SELECT content FROM public_folder_state WHERE id = 1 FOR UPDATE")
                state = folder_state(folder_row)
                if not any(item["id"] == body.folderId for item in state["folders"]):
                    raise HTTPException(404, "Folder not found")
            row = await connection.fetchrow("""INSERT INTO boards (id, name, content, owner_id)
              VALUES ($1, $2, $3::jsonb, $4) RETURNING *""", str(uuid4()), body.name.strip(),
                                            json.dumps(empty_content()), "admin" if body.scope == "mine" else None)
            if state is not None:
                state["boardFolders"][row["id"]] = [body.folderId]
                await connection.execute("UPDATE public_folder_state SET content = $1::jsonb WHERE id = 1",
                                         json.dumps(state))
    if body.folderId:
        await broadcast_folders()
    return board_summary(row)


@app.get("/api/boards/{board_id}")
async def get_board(board_id: str, request: Request):
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow("SELECT * FROM boards WHERE id = $1", board_id)
    if row is None or not board_visible(row, is_admin(request.cookies.get(SESSION_COOKIE))):
        raise HTTPException(404, "Board not found")
    return {**board_summary(row), "revision": row["revision"], "content": content_of(row)}


@app.post("/api/boards/{board_id}/import-legacy")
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
            row = await connection.fetchrow("SELECT content, revision FROM boards WHERE id = $1 FOR UPDATE", board_id)
            if row is None or not board_visible(row, is_admin(request.cookies.get(SESSION_COOKIE))):
                raise HTTPException(404, "Board not found")
            existing = content_of(row)
            if row["revision"] or any(existing.get(kind) for kind in KINDS):
                return {"imported": False}
            await connection.execute("""UPDATE boards SET content = $2::jsonb, revision = 1,
              updated_at = now() WHERE id = $1""", board_id, json.dumps(content))
    await broadcast(board_id, {"type": "snapshot", "revision": 1, "content": content})
    return {"imported": True}


@app.patch("/api/boards/{board_id}")
async def rename_board(board_id: str, body: BoardRename, request: Request):
    if not body.name.strip():
        raise HTTPException(422, "Board name cannot be empty")
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow("""UPDATE boards SET name = $2, updated_at = now()
          WHERE id = $1 AND (owner_id IS NULL OR $3) RETURNING *""",
                                        board_id, body.name.strip(), is_admin(request.cookies.get(SESSION_COOKIE)))
    if row is None:
        raise HTTPException(404, "Board not found")
    return board_summary(row)


@app.delete("/api/boards/{board_id}", status_code=204)
async def delete_board(board_id: str, request: Request):
    require_admin(request)
    async with app.state.pool.acquire() as connection:
        deleted = await connection.fetchval("DELETE FROM boards WHERE id = $1 RETURNING id", board_id)
    if deleted is None:
        raise HTTPException(404, "Board not found")
    async def remove_folder_assignments(state, connection):
        state["boardFolders"].pop(board_id, None)
    await change_folders(remove_folder_assignments)
    await broadcast(board_id, {"type": "deleted"})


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
    members = app.state.rooms.get(board_id, {})
    await broadcast(board_id, {"type": "presence", "participants": [
        {key: member[key] for key in ("id", "name", "color")} for member in members.values()]})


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


async def persist_patch(board_id: str, patch: BoardPatch, sender_id: str):
    validate_patch(patch)
    patch.changes = {kind: clean_items(kind, items) for kind, items in patch.changes.items()}
    async with app.state.room_lock:
        async with app.state.pool.acquire() as connection:
            async with connection.transaction():
                current = await connection.fetchrow("SELECT content, revision FROM boards WHERE id = $1 FOR UPDATE", board_id)
                if current is None:
                    raise HTTPException(404, "Board not found")
                previous = content_of(current)
                removed = {object_id for ids in patch.removed.values() for object_id in ids}
                locks = app.state.locks.get(board_id, {})
                check_patch_locks(previous, patch, locks, sender_id)
                content = apply_patch(previous, patch)
                revision = current["revision"] + 1
                await connection.execute("""UPDATE boards SET content = $2::jsonb, revision = $3,
                  updated_at = now() WHERE id = $1""", board_id, json.dumps(content), revision)
                released = False
                for object_id in removed:
                    if app.state.locks.get(board_id, {}).pop(object_id, None):
                        released = True
    await broadcast(board_id, {"type": "patch", "patch": patch.model_dump(exclude_none=True),
                               "revision": revision, "senderId": sender_id})
    if released:
        await broadcast_locks(board_id)
    return {"revision": revision}


@app.post("/api/boards/{board_id}/patch")
async def patch_board(board_id: str, patch: BoardPatch,
                      request: Request, session_token: str | None = Header(default=None, alias="X-Board-Session")):
    member = next((member for member in app.state.rooms.get(board_id, {}).values()
                   if member["token"] == session_token), None)
    if member is None:
        raise HTTPException(403, "Connect to the board before editing")
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow("SELECT owner_id FROM boards WHERE id = $1", board_id)
    if row is None or not board_visible(row, is_admin(request.cookies.get(SESSION_COOKIE))):
        raise HTTPException(404, "Board not found")
    return await persist_patch(board_id, patch, member["id"])


@app.websocket("/api/boards/{board_id}/ws")
async def board_socket(websocket: WebSocket, board_id: str):
    await websocket.accept()
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow("SELECT * FROM boards WHERE id = $1", board_id)
    if row is None or not board_visible(row, is_admin(websocket.cookies.get(SESSION_COOKIE))):
        await websocket.close(code=4404)
        return
    async with app.state.room_lock:
        room = app.state.rooms.setdefault(board_id, {})
        participant = {"id": str(uuid4()), "name": "Аноним", "color": participant_color(room.values()),
                       "token": secrets.token_urlsafe(32)}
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
                if message.get("type") == "profile":
                    if message.get("name") in ("Аноним", "Саламон М."):
                        participant["name"] = message["name"]
                        await presence(board_id)
                    continue
                if message.get("type") == "cursor":
                    x, y = message.get("x"), message.get("y")
                    if (x is None and y is None) or (isinstance(x, (int, float)) and isinstance(y, (int, float))
                      and math.isfinite(x) and math.isfinite(y) and 0 <= x <= 3840 and 0 <= y <= 2160):
                        await broadcast(board_id, {"type": "cursor", "participantId": participant["id"],
                                                   "x": x, "y": y}, exclude=websocket)
                    continue
                if message.get("type") == "selection":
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
                await persist_patch(board_id, patch, participant["id"])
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
            locks = app.state.locks.get(board_id, {})
            for object_id in list(locks):
                if locks[object_id] == participant["id"]:
                    del locks[object_id]
            if not locks:
                app.state.locks.pop(board_id, None)
        await presence(board_id)
        await broadcast_locks(board_id)
