"""Upload intake shared by resumes and job descriptions.

Reading is bounded (never more than the size limit plus one byte), the type
is validated from content, and the file is opened once (page count, password
protection, corruption) so obviously unusable files are refused before
anything is stored.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from fastapi import UploadFile

from app.core.config import Settings
from app.documents.errors import DocumentExtractionError, UploadRejectedError
from app.documents.extract import probe_document
from app.documents.validation import ValidatedUpload, validate_upload

_READ_CHUNK = 1024 * 1024


@dataclass(frozen=True, slots=True)
class AcceptedUpload:
    upload: ValidatedUpload
    page_count: int | None


async def read_bounded(file: UploadFile, max_bytes: int) -> bytes:
    """Read at most max_bytes + 1 bytes (enough to detect an oversized upload)."""
    chunks: list[bytes] = []
    remaining = max_bytes + 1
    while remaining > 0:
        chunk = await file.read(min(_READ_CHUNK, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


async def accept_upload(file: UploadFile, settings: Settings) -> AcceptedUpload:
    data = await read_bounded(file, settings.upload_max_bytes)
    upload = validate_upload(
        data, filename=file.filename, declared_type=file.content_type, settings=settings
    )
    try:
        page_count = await asyncio.to_thread(
            probe_document, upload.data, upload.file_type, settings
        )
    except DocumentExtractionError as exc:
        raise UploadRejectedError(exc.message, code=exc.code) from exc
    return AcceptedUpload(upload=upload, page_count=page_count)
