import unittest
from contextlib import asynccontextmanager

import httpx

from app import app
from core import empty_content


class LegacyImportTests(unittest.IsolatedAsyncioTestCase):
    async def test_import_reads_board_owner_before_visibility_check(self):
        class Connection:
            @asynccontextmanager
            async def transaction(self):
                yield self

            async def fetchrow(self, query, board_id):
                row = {"content": empty_content(), "revision": 0, "owner_id": None, "allow_editing": True}
                selected = query.split("FROM", 1)[0]
                return {key: value for key, value in row.items() if key in selected}

            async def fetchval(self, query, *args):
                return None

            async def execute(self, query, *args):
                return None

        class Pool:
            @asynccontextmanager
            async def acquire(self):
                yield Connection()

        previous_pool = getattr(app.state, "pool", None)
        previous_rooms = getattr(app.state, "rooms", None)
        app.state.pool = Pool()
        app.state.rooms = {}
        try:
            content = {**empty_content(), "texts": [{"id": "legacy-text", "html": "hello"}]}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/api/boards/id1/import-legacy", json={"content": content})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"imported": True})
        finally:
            app.state.pool = previous_pool
            app.state.rooms = previous_rooms


if __name__ == "__main__":
    unittest.main()
