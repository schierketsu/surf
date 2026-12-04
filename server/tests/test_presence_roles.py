import asyncio
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch

import httpx

from app import app, presence, profile_name


class PresenceRoleTests(unittest.IsolatedAsyncioTestCase):
    async def test_profile_role_follows_authenticated_session(self):
        class Connection:
            async def fetchrow(self, query, board_id):
                return {"owner_id": None}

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

        socket = Socket()
        member = {"id": "guest-1", "profileId": "guest:browser", "name": "Аноним", "color": "#0057FF",
                  "role": "guest", "token": "board-session"}
        previous = (getattr(app.state, "pool", None), getattr(app.state, "rooms", None),
                    getattr(app.state, "room_lock", None))
        app.state.pool = Pool()
        app.state.rooms = {"board": {socket: member}}
        app.state.room_lock = asyncio.Lock()
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                headers = {"X-Board-Session": "board-session"}
                guest = await client.post("/api/boards/board/profile", headers=headers)
                self.assertEqual(guest.json(), {"role": "guest"})
                self.assertEqual(socket.messages[-1]["participants"][0]["role"], "guest")
                stable_name = member["name"]
                self.assertEqual(stable_name, profile_name(client.cookies.get("surf_guest")))

                with patch("app.ADMIN_PASSWORD", "test-password"):
                    login = await client.post("/api/auth/login", json={"password": "test-password"})
                self.assertEqual(login.status_code, 200)
                admin = await client.post("/api/boards/board/profile", headers=headers)
                self.assertEqual(admin.json(), {"role": "admin"})
                self.assertEqual(member["name"], stable_name)
                self.assertEqual(socket.messages[-1]["participants"][0]["role"], "admin")

                await client.post("/api/auth/logout")
                guest_again = await client.post("/api/boards/board/profile", headers=headers)
                self.assertEqual(guest_again.json(), {"role": "guest"})
                self.assertEqual(member["name"], stable_name)
        finally:
            app.state.pool, app.state.rooms, app.state.room_lock = previous

    async def test_departed_participant_remains_in_presence_without_exposing_cookie(self):
        class Connection:
            async def fetch(self, query, board_id):
                return [{"profile_id": "guest:full-secret-cookie", "name": "8Rqvms7J",
                         "color": "#0057FF", "role": "guest"},
                        {"profile_id": "guest:another-cookie", "name": "Online",
                         "color": "#00C853", "role": "admin"}]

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
                                               "name": "Online", "color": "#00C853", "role": "admin"}}}
        try:
            await presence("board")
            participants = socket.messages[-1]["participants"]
            self.assertEqual([item["online"] for item in participants], [True, False])
            self.assertEqual(participants[1]["name"], "8Rqvms7J")
            self.assertNotIn("full-secret-cookie", str(participants))
        finally:
            app.state.pool, app.state.rooms = previous


if __name__ == "__main__":
    unittest.main()
