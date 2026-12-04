import io
import unittest
import zipfile
from unittest.mock import patch

import httpx
from PIL import Image

from app import app


class ConversionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_rejects_unsupported_and_oversized_files(self):
        unsupported = await self.client.post("/api/documents/convert", files={"file": ("notes.txt", b"text")})
        self.assertEqual(unsupported.status_code, 422)
        oversized = await self.client.post("/api/documents/convert", files={"file": ("slides.pptx", b"PK" + b"x" * (10 * 1024 * 1024))})
        self.assertEqual(oversized.status_code, 413)

    async def test_converts_word_and_powerpoint(self):
        filenames = []

        def converted(request):
            filenames.append(request.content)
            return httpx.Response(200, content=b"%PDF-1.7\nconverted")

        for filename, content in (("report.docx", b"PK\x03\x04word"), ("slides.pptx", b"PK\x03\x04slides")):
            converter = httpx.AsyncClient(transport=httpx.MockTransport(converted))
            with patch("documents.httpx.AsyncClient", return_value=converter):
                result = await self.client.post("/api/documents/convert", files={"file": (filename, content)})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.headers["content-type"], "application/pdf")
            self.assertTrue(result.content.startswith(b"%PDF-"))
        self.assertEqual(len(filenames), 2)
        self.assertIn(b'report.docx', filenames[0])
        self.assertIn(b'slides.pptx', filenames[1])

    async def test_reports_failed_conversion(self):
        converter = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(400)))
        with patch("documents.httpx.AsyncClient", return_value=converter):
            result = await self.client.post("/api/documents/convert", files={"file": ("bad.docx", b"PK\x03\x04bad")})
        self.assertEqual(result.status_code, 422)

    async def test_retries_failed_presentation_with_static_gif(self):
        animated = io.BytesIO()
        frames = [Image.new("RGB", (16, 16), color) for color in ("red", "blue")]
        frames[0].save(animated, format="GIF", save_all=True, append_images=frames[1:], duration=200, loop=0)
        presentation = io.BytesIO()
        with zipfile.ZipFile(presentation, "w") as archive:
            archive.writestr("ppt/media/image1.gif", animated.getvalue())
            archive.writestr("ppt/slides/slide1.xml", b"<slide/>")

        requests = []

        def converted(request):
            requests.append(request.content)
            return httpx.Response(422 if len(requests) == 1 else 200,
                                  content=b"%PDF-1.7\nconverted" if len(requests) == 2 else b"")

        converter = httpx.AsyncClient(transport=httpx.MockTransport(converted))
        with patch("documents.httpx.AsyncClient", return_value=converter):
            result = await self.client.post("/api/documents/convert",
                                            files={"file": ("slides.pptx", presentation.getvalue())})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(requests), 2)
        self.assertIn(animated.getvalue(), requests[0])
        with zipfile.ZipFile(io.BytesIO(requests[1][requests[1].index(b"PK\x03\x04"):])) as archive:
            with Image.open(io.BytesIO(archive.read("ppt/media/image1.gif"))) as image:
                self.assertEqual(image.n_frames, 1)
            self.assertEqual(archive.read("ppt/slides/slide1.xml"), b"<slide/>")


if __name__ == "__main__":
    unittest.main()
