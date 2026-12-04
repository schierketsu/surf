"""Shared administrator folder storage and endpoints."""

import json
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect

from core import FolderLegacyImport, FolderWrite, SESSION_COOKIE, check_folder, folder_state, is_admin, require_admin
from runtime import app

router = APIRouter()
MAX_FOLDERS = 10
FOLDER_COLORS = ("#0057FF", "#00C853", "#7C3AED", "#FF3366", "#FF6D00",
                 "#E60023", "#00AFAF", "#D500F9", "#84CC16", "#272727")

@router.get("/api/folders")
async def list_folders(request: Request):
    require_admin(request)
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


@router.post("/api/folders", status_code=201)
async def create_folder(body: FolderWrite, request: Request):
    require_admin(request)
    name, color = check_folder(body.name, body.color)

    async def change(state, connection):
        if len(state["folders"]) >= MAX_FOLDERS or any(item["color"].upper() == color for item in state["folders"]):
            raise HTTPException(409, "Folder limit or color already used")
        folder = {"id": str(uuid4()), "name": name, "color": color, "scope": "public"}
        state["folders"].insert(0, folder)
        return folder

    return await change_folders(change)


@router.patch("/api/folders/{folder_id}")
async def edit_folder(folder_id: str, body: FolderWrite, request: Request):
    require_admin(request)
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


@router.delete("/api/folders/{folder_id}", status_code=204)
async def delete_folder(folder_id: str, request: Request):
    require_admin(request)
    async def change(state, connection):
        if not any(item["id"] == folder_id for item in state["folders"]):
            raise HTTPException(404, "Folder not found")
        state["folders"] = [item for item in state["folders"] if item["id"] != folder_id]
        state["boardFolders"] = {board_id: [item for item in ids if item != folder_id]
                                 for board_id, ids in state["boardFolders"].items()}

    await change_folders(change)


@router.post("/api/boards/{board_id}/folders/{folder_id}")
async def toggle_board_folder(board_id: str, folder_id: str, request: Request):
    require_admin(request)
    async def change(state, connection):
        if not await connection.fetchval("SELECT 1 FROM boards WHERE id = $1", board_id):
            raise HTTPException(404, "Board not found")
        if not any(item["id"] == folder_id for item in state["folders"]):
            raise HTTPException(404, "Folder not found")
        ids = state["boardFolders"].get(board_id, [])
        state["boardFolders"][board_id] = [item for item in ids if item != folder_id] if folder_id in ids else [*ids, folder_id]
        return {"assigned": folder_id in state["boardFolders"][board_id]}

    return await change_folders(change)


@router.post("/api/folders/import-legacy")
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


@router.post("/api/folders/import-personal")
async def import_personal_folders(body: FolderLegacyImport, request: Request):
    """Merge this administrator's former browser-only folders into shared storage."""
    require_admin(request)

    async def change(state, connection):
        known_boards = {row["id"] for row in await connection.fetch("SELECT id FROM boards")}
        existing_ids = {item["id"] for item in state["folders"]}
        used_colors = {item["color"].upper() for item in state["folders"]}
        imported_ids = set()
        for item in body.folders:
            if len(state["folders"]) >= MAX_FOLDERS:
                break
            if item.get("scope") != "mine" or not isinstance(item.get("id"), str) or not item["id"]:
                continue
            if item["id"] in existing_ids or not isinstance(item.get("name"), str) or not isinstance(item.get("color"), str):
                continue
            try:
                name, color = check_folder(item["name"][:12], item["color"])
            except HTTPException:
                continue
            if color in used_colors:
                color = next((option for option in FOLDER_COLORS if option not in used_colors), None)
            if color is None:
                break
            state["folders"].append({"id": item["id"], "name": name, "color": color, "scope": "public"})
            existing_ids.add(item["id"])
            imported_ids.add(item["id"])
            used_colors.add(color)
        for board_id, folder_ids in body.boardFolders.items():
            if board_id not in known_boards:
                continue
            existing = state["boardFolders"].get(board_id, [])
            state["boardFolders"][board_id] = list(dict.fromkeys([*existing,
                *(folder_id for folder_id in folder_ids if folder_id in imported_ids)]))
        return {"imported": bool(imported_ids)}

    return await change_folders(change)


@router.websocket("/api/folders/ws")
async def folders_socket(websocket: WebSocket):
    await websocket.accept()
    if not is_admin(websocket.cookies.get(SESSION_COOKIE)):
        await websocket.close(code=4403)
        return
    app.state.folder_sockets.add(websocket)
    try:
        await websocket.send_json({"type": "folders-changed"})
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        app.state.folder_sockets.discard(websocket)
