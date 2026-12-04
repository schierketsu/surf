"""Office document conversion endpoint."""

import io
import zipfile
from pathlib import Path

import httpx
from PIL import Image
from fastapi import APIRouter, File, HTTPException, Response, UploadFile

from core import GOTENBERG_URL, MAX_CONVERTED_PDF_BYTES, MAX_OFFICE_BYTES, OFFICE_TYPES

router = APIRouter()

def flatten_animated_gifs_in_pptx(content: bytes) -> bytes | None:
    """Make a conversion-only copy with animated GIFs reduced to their first frame."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as source:
            members = source.infolist()
            if len(members) > 1000 or sum(member.file_size for member in members) > 100 * 1024 * 1024:
                return None
            replacements = {}
            for member in members:
                if not member.filename.lower().startswith("ppt/media/") or not member.filename.lower().endswith(".gif"):
                    continue
                with Image.open(io.BytesIO(source.read(member))) as image:
                    if image.width * image.height > 20_000_000 or getattr(image, "n_frames", 1) < 2:
                        continue
                    first_frame = image.copy()
                    first_frame.info.pop("loop", None)
                    first_frame.info.pop("duration", None)
                    output = io.BytesIO()
                    first_frame.save(output, format="GIF", save_all=False)
                    replacements[member.filename] = output.getvalue()
            if not replacements:
                return None
            output = io.BytesIO()
            with zipfile.ZipFile(output, "w") as target:
                for member in members:
                    target.writestr(member, replacements.get(member.filename, source.read(member)))
            return output.getvalue()
    except (OSError, RuntimeError, ValueError, Image.DecompressionBombError):
        return None


@router.post("/api/documents/convert")
async def convert_office_document(file: UploadFile = File(...)):
    filename = Path((file.filename or "").replace("\\", "/")).name
    extension = Path(filename).suffix.lower()
    if extension not in OFFICE_TYPES:
        raise HTTPException(422, "Поддерживаются только файлы Word (.doc, .docx) и PowerPoint (.ppt, .pptx)")
    content = await file.read(MAX_OFFICE_BYTES + 1)
    await file.close()
    if len(content) > MAX_OFFICE_BYTES:
        raise HTTPException(413, "Файл больше 10 МБ")
    if not content:
        raise HTTPException(422, "Файл пуст")
    if extension in (".docx", ".pptx") and not content.startswith(b"PK"):
        raise HTTPException(422, "Некорректный файл Office")

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(65, connect=5)) as client:
            for attempt in range(2):
                async with client.stream("POST", f"{GOTENBERG_URL}/forms/libreoffice/convert",
                                         files={"files": (filename, content, OFFICE_TYPES[extension])}) as result:
                    if result.status_code in (400, 422) and attempt == 0 and extension == ".pptx":
                        flattened = flatten_animated_gifs_in_pptx(content)
                        if flattened is not None:
                            content = flattened
                            continue
                    if result.status_code != 200:
                        if result.status_code in (400, 422):
                            raise HTTPException(422, "Не удалось преобразовать документ. Проверьте файл")
                        if result.status_code == 413:
                            raise HTTPException(413, "Файл слишком большой для конвертации")
                        raise HTTPException(502, "Сервис конвертации временно недоступен")
                    chunks = []
                    size = 0
                    async for chunk in result.aiter_bytes():
                        size += len(chunk)
                        if size > MAX_CONVERTED_PDF_BYTES:
                            raise HTTPException(413, "Полученный PDF больше 32 МБ")
                        chunks.append(chunk)
                    break
    except httpx.TimeoutException as error:
        raise HTTPException(504, "Превышено время конвертации документа") from error
    except httpx.RequestError as error:
        raise HTTPException(502, "Сервис конвертации временно недоступен") from error
    pdf = b"".join(chunks)
    if not pdf.startswith(b"%PDF-"):
        raise HTTPException(502, "Сервис конвертации вернул некорректный PDF")
    return Response(content=pdf, media_type="application/pdf")
