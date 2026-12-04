import json
import unittest
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from unittest.mock import patch

import httpx

from app import app


class FolderConnection:
    def __init__(self):
        self.state = {"folders": [], "boardFolders": {}}
        self.boards = {}

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetchrow(self, query, *args):
        if "SELECT content FROM public_folder_state" in query:
            return {"content": json.loads(json.dumps(self.state))}
        if "INSERT INTO boards" in query:
            board = {"id": args[0], "name": args[1], "content": args[2], "owner_id": args[3],
                     "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc)}
            self.boards[board["id"]] = board
            return board
        raise AssertionError(query)

    async def fetchval(self, query, *args):
        if "SELECT 1 FROM boards WHERE id" in query:
            return 1 if args[0] in self.boards else None
        raise AssertionError(query)

    async def fetch(self, query, *args):
        if "SELECT id FROM boards" in query:
            return [{"id": board_id} for board_id in self.boards]
        raise AssertionError(query)

    async def execute(self, query, *args):
        if "UPDATE public_folder_state" in query:
            self.state = json.loads(args[0])
            return
        raise AssertionError(query)


class FolderPool:
    def __init__(self, connection):
        self.connection = connection

    @asynccontextmanager
    async def acquire(self):
        yield self.connection


class UnifiedFolderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.previous = (getattr(app.state, "pool", None), getattr(app.state, "folder_sockets", None))
        self.connection = FolderConnection()
        app.state.pool = FolderPool(self.connection)
        app.state.folder_sockets = set()

    async def asyncTearDown(self):
        app.state.pool, app.state.folder_sockets = self.previous

    async def test_same_folder_can_tag_private_and_public_boards(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            with patch("auth_routes.ADMIN_PASSWORD", ""):
                self.assertEqual((await client.post("/api/auth/login")).status_code, 200)
            folder = await client.post("/api/folders", json={"name": "Project", "color": "#0057FF"})
            self.assertEqual(folder.status_code, 201)
            folder_id = folder.json()["id"]
            private = await client.post("/api/boards", json={"name": "Private", "scope": "mine", "folderId": folder_id})
            public = await client.post("/api/boards", json={"name": "Public", "scope": "public", "folderId": folder_id})
            self.assertEqual(private.status_code, 201)
            self.assertEqual(public.status_code, 201)
            state = (await client.get("/api/folders")).json()
            self.assertEqual(state["boardFolders"][private.json()["id"]], [folder_id])
            self.assertEqual(state["boardFolders"][public.json()["id"]], [folder_id])
            removed = await client.post(f"/api/boards/{private.json()['id']}/folders/{folder_id}")
            self.assertEqual(removed.json(), {"assigned": False})
            await client.post("/api/auth/logout")
            self.assertEqual((await client.get("/api/folders")).status_code, 403)
            self.assertEqual((await client.post(f"/api/boards/{private.json()['id']}/folders/{folder_id}")).status_code, 403)

    async def test_browser_only_folder_merges_into_shared_state(self):
        self.connection.state["folders"] = [{"id": "shared", "name": "Shared", "color": "#0057FF", "scope": "public"}]
        self.connection.boards["private"] = {"id": "private"}
        payload = {"folders": [{"id": "personal", "name": "Personal", "color": "#0057FF", "scope": "mine"}],
                   "boardFolders": {"private": ["personal"]}}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            with patch("auth_routes.ADMIN_PASSWORD", ""):
                await client.post("/api/auth/login")
            imported = await client.post("/api/folders/import-personal", json=payload)
            self.assertEqual(imported.json(), {"imported": True})
            state = (await client.get("/api/folders")).json()
            self.assertEqual([folder["id"] for folder in state["folders"]], ["shared", "personal"])
            self.assertEqual(state["folders"][1]["color"], "#00C853")
            self.assertEqual(state["boardFolders"]["private"], ["personal"])
            again = await client.post("/api/folders/import-personal", json=payload)
            self.assertEqual(again.json(), {"imported": False})
            self.assertEqual(len(self.connection.state["folders"]), 2)


if __name__ == "__main__":
    unittest.main()
