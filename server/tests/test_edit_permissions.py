import asyncio
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch
from uuid import UUID

from fastapi import HTTPException, Request

from app import app
from board_routes import EditingSettings, ParticipantEditing, set_board_editing, set_participant_editing
from core import BoardPatch, empty_content
from presence import persist_patch


class EditPermissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_viewer_patch_is_rejected_before_board_update(self):
        class Connection:
            @asynccontextmanager
            async def transaction(self):
                yield self

            async def fetchrow(self, query, *args):
                return {"content": empty_content(), "revision": 0,
                        "owner_id": None, "allow_editing": False}

            async def execute(self, query, *args):
                raise AssertionError("Viewer must not update a board")

        class Pool:
            @asynccontextmanager
            async def acquire(self):
                yield Connection()

        previous = (getattr(app.state, "pool", None), getattr(app.state, "room_lock", None))
        app.state.pool = Pool()
        app.state.room_lock = asyncio.Lock()
        try:
            participant = {"id": "session", "profileId": "guest:viewer", "role": "guest", "editOverride": None}
            with self.assertRaises(HTTPException) as error:
                await persist_patch("board", BoardPatch(changes={"texts": [{"id": "text", "html": "change"}]}),
                                    participant, "Viewer", False)
            self.assertEqual(error.exception.status_code, 403)
        finally:
            app.state.pool, app.state.room_lock = previous

    async def test_disabling_editing_revokes_guest_lock_and_cursor(self):
        class Connection:
            async def fetchrow(self, query, *args):
                return {"owner_id": "guest:owner"}

            async def execute(self, query, *args):
                return None

        class Pool:
            @asynccontextmanager
            async def acquire(self):
                yield Connection()

        request = Request({"type": "http", "headers": []})
        request.state.guest_id = "owner"
        guest = {"id": "guest-session", "profileId": "guest:viewer", "role": "guest",
                 "editOverride": None, "canEdit": True}
        previous = (getattr(app.state, "pool", None), getattr(app.state, "room_lock", None),
                    getattr(app.state, "rooms", None), getattr(app.state, "locks", None))
        app.state.pool = Pool()
        app.state.room_lock = asyncio.Lock()
        app.state.rooms = {"board": {object(): guest}}
        app.state.locks = {"board": {"text": "guest-session"}}
        try:
            with patch("board_routes.presence", new_callable=AsyncMock), \
                 patch("board_routes.broadcast", new_callable=AsyncMock) as broadcast, \
                 patch("board_routes.broadcast_locks", new_callable=AsyncMock):
                result = await set_board_editing("board", EditingSettings(allowEditing=False), request)
            self.assertEqual(result, {"allowEditing": False})
            self.assertFalse(guest["canEdit"])
            self.assertEqual(app.state.locks["board"], {})
            self.assertEqual(broadcast.await_args.args[1]["type"], "cursor")
        finally:
            app.state.pool, app.state.room_lock, app.state.rooms, app.state.locks = previous

    async def test_owner_can_grant_individual_exception(self):
        class Connection:
            async def fetchrow(self, query, *args):
                if "FROM boards" in query:
                    return {"owner_id": "guest:owner", "allow_editing": False}
                return {"profile_id": "guest:viewer"}

            async def execute(self, query, *args):
                self.saved = args[2]

        class Pool:
            def __init__(self):
                self.connection = Connection()

            @asynccontextmanager
            async def acquire(self):
                yield self.connection

        request = Request({"type": "http", "headers": []})
        request.state.guest_id = "owner"
        guest = {"id": "guest-session", "profileId": "guest:viewer", "role": "guest",
                 "editOverride": None, "canEdit": False}
        previous = (getattr(app.state, "pool", None), getattr(app.state, "room_lock", None),
                    getattr(app.state, "rooms", None), getattr(app.state, "locks", None))
        pool = Pool()
        app.state.pool = pool
        app.state.room_lock = asyncio.Lock()
        app.state.rooms = {"board": {object(): guest}}
        app.state.locks = {}
        try:
            with patch("board_routes.presence", new_callable=AsyncMock), \
                 patch("board_routes.broadcast_locks", new_callable=AsyncMock):
                result = await set_participant_editing("board", UUID("12345678-1234-1234-1234-123456789abc"),
                                                       ParticipantEditing(editOverride=True), request)
            self.assertEqual(result, {"editOverride": True})
            self.assertTrue(pool.connection.saved)
            self.assertTrue(guest["editOverride"])
            self.assertTrue(guest["canEdit"])
        finally:
            app.state.pool, app.state.room_lock, app.state.rooms, app.state.locks = previous


if __name__ == "__main__":
    unittest.main()
