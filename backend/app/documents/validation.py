"""Upload validation: size, real file type, declared type, archive limits, filename.

The file type is decided by the content (magic bytes and, for DOCX, the
package structure). The extension and the client's declared MIME type must
agree with it; neither is ever trusted on its own.
"""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from enum import StrEnum

from fastapi import status

from app.core.config import Settings
from app.core.errors import ErrorCode
from app.documents.errors import UploadRejectedError


class FileType(StrEnum):
    PDF = "pdf"
    DOCX = "docx"

    @property
    def mime_type(self) -> str:
        return _MIME[self]

    @property
    def extension(self) -> str:
        return f".{self.value}"


_MIME = {
    FileType.PDF: "application/pdf",
    FileType.DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
# Declared types browsers and OSes actually send for these files.
_ACCEPTED_DECLARED = {
    FileType.PDF: {"application/pdf", "application/x-pdf", "application/acrobat"},
    FileType.DOCX: {_MIME[FileType.DOCX], "application/zip", "application/x-zip-compressed"},
}
_GENERIC_DECLARED = {"", "application/octet-stream", "binary/octet-stream"}

_DOCX_MAIN_PART = "word/document.xml"
_DOCX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # legacy .doc / encrypted Office files

MAX_FILENAME_BYTES = 255
_RESERVED_CHARS = re.compile(r'[<>:"/\\|?*]')
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class ValidatedUpload:
    data: bytes
    file_type: FileType
    filename: str  # sanitized; display only, never used as a path
    size: int
    sha256: str


def sanitize_filename(raw: str | None, *, fallback: str = "document") -> str:
    """A safe display name: no directories, control or bidi characters, bounded length."""
    name = raw or ""
    name = re.split(r"[/\\]", name)[-1]  # drop any directory part, POSIX or Windows
    name = unicodedata.normalize("NFKC", name)
    # Cc: control characters, Cf: format characters such as RTL overrides (U+202E).
    name = "".join(ch for ch in name if unicodedata.category(ch) not in {"Cc", "Cf"})
    name = _RESERVED_CHARS.sub("_", name)
    name = _WHITESPACE.sub(" ", name).strip().lstrip(".").strip()
    if not name or set(name) <= {".", "_", " "}:
        name = fallback
    if len(name.encode("utf-8")) > MAX_FILENAME_BYTES:
        stem, dot, ext = name.rpartition(".")
        ext = f".{ext}" if dot and len(ext) <= 10 else ""
        stem = stem if dot and ext else name
        budget = MAX_FILENAME_BYTES - len(ext.encode("utf-8"))
        stem = stem.encode("utf-8")[:budget].decode("utf-8", errors="ignore")
        name = stem + ext
    return name


def _extension_type(filename: str) -> FileType | None:
    lower = filename.lower()
    for file_type in FileType:
        if lower.endswith(file_type.extension):
            return file_type
    return None


def _reject(code: ErrorCode, message: str, status_code: int = 422) -> UploadRejectedError:
    return UploadRejectedError(message, code=code, status_code=status_code)


def sniff_file_type(data: bytes) -> FileType | None:
    # The PDF header may be preceded by junk; readers accept it within 1 KiB.
    if b"%PDF-" in data[:1024]:
        return FileType.PDF
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.namelist())
                if _DOCX_MAIN_PART in names and "[Content_Types].xml" in names:
                    content_types = archive.read("[Content_Types].xml")[:65536]
                    if _DOCX_CONTENT_TYPE.encode() in content_types:
                        return FileType.DOCX
        except (zipfile.BadZipFile, OSError, KeyError, RuntimeError):
            return None
    return None


def check_docx_archive(data: bytes, settings: Settings) -> None:
    """Refuse zip bombs and odd archives before any XML is parsed."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        raise _reject(ErrorCode.DOCUMENT_CORRUPTED, "This DOCX file is damaged.") from exc
    if len(infos) > settings.docx_max_entries:
        raise _reject(ErrorCode.DOCUMENT_CORRUPTED, "This DOCX file has an unusual structure.")
    total = 0
    for info in infos:
        if info.flag_bits & 0x1:
            raise _reject(ErrorCode.DOCUMENT_ENCRYPTED, "Encrypted DOCX files aren't supported.")
        total += info.file_size
        ratio = info.file_size / max(info.compress_size, 1)
        if info.file_size > 1024 * 1024 and ratio > settings.docx_max_compression_ratio:
            raise _reject(ErrorCode.FILE_TOO_LARGE, "This DOCX file expands to too much data.", 413)
    if total > settings.docx_max_uncompressed_bytes:
        raise _reject(ErrorCode.FILE_TOO_LARGE, "This DOCX file expands to too much data.", 413)


def validate_upload(
    data: bytes, *, filename: str | None, declared_type: str | None, settings: Settings
) -> ValidatedUpload:
    size = len(data)
    if size == 0:
        raise _reject(ErrorCode.EMPTY_FILE, "The file is empty.")
    if size > settings.upload_max_bytes:
        limit_mb = settings.upload_max_bytes // (1024 * 1024)
        raise _reject(
            ErrorCode.FILE_TOO_LARGE,
            f"The file is larger than the {limit_mb} MB limit.",
            status.HTTP_413_CONTENT_TOO_LARGE,
        )
    safe_name = sanitize_filename(filename)
    by_extension = _extension_type(safe_name)
    if by_extension is None:
        raise _reject(
            ErrorCode.UNSUPPORTED_FILE_TYPE,
            "Only PDF and DOCX files are supported.",
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        )
    if data.startswith(_OLE_MAGIC):
        raise _reject(
            ErrorCode.UNSUPPORTED_FILE_TYPE,
            "Legacy .doc and password-protected Office files aren't supported. "
            "Save it as .docx or PDF and try again.",
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        )
    by_content = sniff_file_type(data)
    if by_content is None:
        raise _reject(
            ErrorCode.UNSUPPORTED_FILE_TYPE,
            f"This file isn't a valid {by_extension.value.upper()} document.",
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        )
    if by_content is not by_extension:
        raise _reject(
            ErrorCode.FILE_TYPE_MISMATCH,
            f"The file's extension says {by_extension.value.upper()} but its content is "
            f"{by_content.value.upper()}. Rename it or export it again.",
        )
    declared = (declared_type or "").split(";")[0].strip().lower()
    if declared not in _GENERIC_DECLARED and declared not in _ACCEPTED_DECLARED[by_content]:
        raise _reject(
            ErrorCode.FILE_TYPE_MISMATCH,
            "The file's declared type doesn't match its content.",
        )
    if by_content is FileType.DOCX:
        check_docx_archive(data, settings)
    return ValidatedUpload(
        data=data,
        file_type=by_content,
        filename=safe_name,
        size=size,
        sha256=hashlib.sha256(data).hexdigest(),
    )
