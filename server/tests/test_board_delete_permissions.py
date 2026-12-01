import unittest

import httpx

from app import app


class BoardDeletePermissionsTests(unittest.IsolatedAsyncioTestCase):
    async def test_guest_cannot_delete_public_board(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.delete("/api/boards/public-board")

        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
