import unittest
from contextlib import asynccontextmanager

import httpx

from app import app


class BoardDeletePermissionsTests(unittest.IsolatedAsyncioTestCase):
    async def test_guest_cannot_delete_public_board(self):
        class Connection:
            async def fetchval(self, query, *args):
                return None

        class Pool:
            @asynccontextmanager
            async def acquire(self):
                yield Connection()

        previous = getattr(app.state, "pool", None)
        app.state.pool = Pool()
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.delete("/api/boards/public-board")
            self.assertEqual(response.status_code, 404)
        finally:
            app.state.pool = previous


if __name__ == "__main__":
    unittest.main()
