import asyncio
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch

import httpx

from app import app
from core import profile_name
from presence import presence


class PresenceRoleTests(unittest.IsolatedAsyncioTestCase):
    async def test_profile_role_follows_authenticated_session(self):
        class Connection:
            async def fetchrow(self, query, board_id):
                return {"owner_id": None, "allow_editing": True}

            async def fetch(self, query, board_id):
                return []

            async def execute(self, query, *args):
                return None

        class Pool:
            @asynccontextmanager
            async def acquire(self):
                yield Connection()

        class Socket:
            def __init__(self):
                self.messages = []

            async def send_json(self, payload):
                self.messages.append(payload)

            async def close(self, code=1000):
                pass

        socket = Socket()
        member = {"id": "guest-1", "profileId": "guest:browser", "name": "Аноним", "color": "#0057FF",
                  "role": "guest", "token": "board-session", "publicId": "participant-1", "editOverride": None}
        previous = (getattr(app.state, "pool", None), getattr(app.state, "rooms", None),
                    getattr(app.state, "room_lock", None))
        app.state.pool = Pool()
        app.state.rooms = {"board": {socket: member}}
        app.state.room_lock = asyncio.Lock()
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                await client.get("/api/auth/me")
                member["profileId"] = f"guest:{client.cookies.get('surf_guest')}"
                headers = {"X-Board-Session": "board-session"}
                guest = await client.post("/api/boards/board/profile", headers=headers)
                self.assertEqual(guest.json(), {"role": "guest"})
                self.assertEqual(next(item for item in reversed(socket.messages) if item["type"] == "presence")["participants"][0]["role"], "guest")
                stable_name = member["name"]
                self.assertEqual(stable_name, profile_name(client.cookies.get("surf_guest")))

                with patch("auth_routes.ADMIN_PASSWORD", "test-password"):
                    login = await client.post("/api/auth/login", json={"password": "test-password"})
                self.assertEqual(login.status_code, 200)
                admin = await client.post("/api/boards/board/profile", headers=headers)
                self.assertEqual(admin.json(), {"role": "admin"})
                self.assertEqual(member["name"], stable_name)
                self.assertEqual(next(item for item in reversed(socket.messages) if item["type"] == "presence")["participants"][0]["role"], "admin")

                await client.post("/api/auth/logout")
                guest_again = await client.post("/api/boards/board/profile", headers=headers)
                self.assertEqual(guest_again.json(), {"role": "guest"})
                self.assertEqual(member["name"], stable_name)
        finally:
            app.state.pool, app.state.rooms, app.state.room_lock = previous

    async def test_departed_participant_remains_in_presence_without_exposing_cookie(self):
        class Connection:
            async def fetchrow(self, query, board_id):
                return {"owner_id": None, "allow_editing": True}

            async def fetch(self, query, board_id):
                return [{"profile_id": "guest:full-secret-cookie", "name": "8Rqvms7J",
                         "color": "#0057FF", "role": "guest", "public_id": "participant-1", "edit_override": None},
                        {"profile_id": "guest:another-cookie", "name": "Online",
                         "color": "#00C853", "role": "admin", "public_id": "participant-2", "edit_override": None}]

        class Pool:
            @asynccontextmanager
            async def acquire(self):
                yield Connection()

        class Socket:
            def __init__(self):
                self.messages = []

            async def send_json(self, payload):
                self.messages.append(payload)

        socket = Socket()
        previous = (getattr(app.state, "pool", None), getattr(app.state, "rooms", None))
        app.state.pool = Pool()
        app.state.rooms = {"board": {socket: {"id": "online", "profileId": "guest:another-cookie",
                                               "name": "Online", "color": "#00C853", "role": "admin",
                                               "publicId": "participant-2", "editOverride": None}}}
        try:
            await presence("board")
            participants = next(item for item in socket.messages if item["type"] == "presence")["participants"]
            self.assertEqual([item["online"] for item in participants], [True, False])
            self.assertEqual(participants[1]["name"], "8Rqvms7J")
            self.assertNotIn("full-secret-cookie", str(participants))
        finally:
            app.state.pool, app.state.rooms = previous

    async def test_owner_is_listed_even_before_first_connection(self):
        owner_token = "8Rqvms7J" + "x" * 35

        class Connection:
            async def fetchrow(self, query, board_id):
                return {"owner_id": f"guest:{owner_token}", "allow_editing": True}

            async def fetch(self, query, board_id):
                return []

        class Pool:
            @asynccontextmanager
            async def acquire(self):
                yield Connection()

        class Socket:
            def __init__(self):
                self.messages = []

            async def send_json(self, payload):
                self.messages.append(payload)

        socket = Socket()
        previous = (getattr(app.state, "pool", None), getattr(app.state, "rooms", None))
        app.state.pool = Pool()
        app.state.rooms = {"board": {socket: {"id": "admin", "profileId": "guest:admin-browser",
                                               "name": "Admin", "color": "#0057FF", "role": "admin",
                                               "publicId": "participant-3", "editOverride": None}}}
        try:
            await presence("board")
            participants = next(item for item in socket.messages if item["type"] == "presence")["participants"]
            self.assertEqual(len(participants), 2)
            self.assertEqual(participants[1]["name"], "8Rqvms7J")
            self.assertTrue(participants[1]["owner"])
            self.assertFalse(participants[1]["online"])
            self.assertNotIn(owner_token, str(participants))
        finally:
            app.state.pool, app.state.rooms = previous


if __name__ == "__main__":
    unittest.main()
