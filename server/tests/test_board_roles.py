import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch

import httpx

from app import app
from core import board_can_edit, board_summary, board_visible, profile_name


class BoardRoleTests(unittest.IsolatedAsyncioTestCase):
    def test_board_editing_uses_default_exception_and_privileged_roles(self):
        board = {"owner_id": "guest:owner", "allow_editing": False}
        self.assertFalse(board_can_edit(board, False, "guest:viewer"))
        self.assertTrue(board_can_edit(board, False, "guest:viewer", True))
        self.assertTrue(board_can_edit(board, False, "guest:owner"))
        self.assertTrue(board_can_edit(board, True, "guest:admin"))
        board["allow_editing"] = True
        self.assertTrue(board_can_edit(board, False, "guest:viewer"))
        self.assertFalse(board_can_edit(board, False, "guest:viewer", False))

    async def test_browser_identity_stays_the_same_when_role_changes(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            guest = (await client.get("/api/auth/me")).json()
            self.assertRegex(guest["name"], r"^[A-Za-z0-9_-]{8}$")
            self.assertEqual(guest["role"], "guest")
            with patch("auth_routes.ADMIN_PASSWORD", ""):
                admin = (await client.post("/api/auth/login")).json()
            self.assertEqual(admin["name"], guest["name"])
            self.assertEqual(admin["role"], "admin")
            self.assertEqual((await client.get("/api/auth/me")).json()["name"], guest["name"])
            logged_out = (await client.post("/api/auth/logout")).json()
            self.assertEqual(logged_out["name"], guest["name"])
            self.assertEqual(logged_out["role"], "guest")

    def test_display_identifier_uses_existing_guest_suffix(self):
        self.assertEqual(profile_name("8Rqvms7J-rest-of-browser-token"), "8Rqvms7J")

    async def test_admin_board_listing_uses_browser_identity(self):
        class Connection:
            owner = None

            async def execute(self, query, *args):
                self.owner = args[0]

            async def fetch(self, query, *args):
                self.owner = args[0]
                return []

        class Pool:
            def __init__(self):
                self.connection = Connection()

            @asynccontextmanager
            async def acquire(self):
                yield self.connection

        previous = getattr(app.state, "pool", None)
        pool = Pool()
        app.state.pool = pool
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                await client.get("/api/auth/me")
                with patch("auth_routes.ADMIN_PASSWORD", ""):
                    await client.post("/api/auth/login")
                response = await client.get("/api/boards")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(pool.connection.owner, f"guest:{client.cookies.get('surf_guest')}")
        finally:
            app.state.pool = previous

    def test_old_admin_private_board_is_still_shown_as_owned(self):
        from datetime import datetime, timezone
        row = {"id": "old", "name": "Old", "created_at": datetime.now(timezone.utc),
               "updated_at": datetime.now(timezone.utc), "content": {"preview": ""}, "owner_id": "admin"}
        summary = board_summary(row, "guest:browser", admin=True)
        self.assertTrue(summary["owned"])
        self.assertEqual(summary["ownerName"], "Саламон М.")

    def test_guest_board_summary_uses_public_name_without_exposing_owner_cookie(self):
        from datetime import datetime, timezone

        token = "8Rqvms7J" + "x" * 35
        row = {"id": "guest-board", "name": "Board", "created_at": datetime.now(timezone.utc),
               "updated_at": datetime.now(timezone.utc), "content": {"preview": ""},
               "owner_id": f"guest:{token}"}
        summary = board_summary(row, "guest:another-browser", admin=True)
        self.assertEqual(summary["ownerName"], "8Rqvms7J")
        self.assertNotIn(token, str(summary))

    async def test_demo_admin_password_is_optional(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            with patch("auth_routes.ADMIN_PASSWORD", ""):
                status = (await client.get("/api/auth/me")).json()
                self.assertFalse(status["demoAdminPasswordRequired"])
                self.assertEqual((await client.post("/api/auth/login")).status_code, 200)
            with patch("auth_routes.ADMIN_PASSWORD", "correct"):
                self.assertTrue((await client.get("/api/auth/me")).json()["demoAdminPasswordRequired"])
                self.assertEqual((await client.post("/api/auth/login", json={"password": "wrong"})).status_code, 401)
                self.assertEqual((await client.post("/api/auth/login", json={"password": "correct"})).status_code, 200)

    async def test_guest_cannot_create_shared_board_or_read_folders(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            shared = await client.post("/api/boards", json={"name": "Shared", "scope": "public"})
            tagged_private = await client.post("/api/boards", json={"name": "Private", "scope": "mine", "folderId": "folder"})
            folders = await client.get("/api/folders")
        self.assertEqual(shared.status_code, 403)
        self.assertEqual(tagged_private.status_code, 403)
        self.assertEqual(folders.status_code, 403)

    async def test_five_board_limit_is_checked_on_server(self):
        class Connection:
            @asynccontextmanager
            async def transaction(self):
                yield

            async def execute(self, query, *args):
                return "SELECT 1"

            async def fetchval(self, query, *args):
                return 5

        class Pool:
            @asynccontextmanager
            async def acquire(self):
                yield Connection()

        previous = getattr(app.state, "pool", None)
        app.state.pool = Pool()
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/api/boards", json={"name": "Sixth", "scope": "mine"})
            self.assertEqual(response.status_code, 409)
        finally:
            app.state.pool = previous

    def test_guest_sees_only_own_private_board(self):
        board = {"owner_id": "guest:one"}
        self.assertTrue(board_visible(board, False, "guest:one"))
        self.assertFalse(board_visible(board, False, "guest:two"))
        self.assertTrue(board_visible(board, True, "admin"))


if __name__ == "__main__":
    unittest.main()
