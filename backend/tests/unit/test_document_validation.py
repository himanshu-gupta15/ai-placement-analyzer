"""Upload validation: everything about the file is untrusted."""

from __future__ import annotations

import pytest

from app.core.errors import ErrorCode
from app.documents.errors import UploadRejectedError
from app.documents.validation import FileType, sanitize_filename, validate_upload
from tests.conftest import make_settings
from tests.document_fixtures import (
    DOCM_MAIN,
    DOCX_MIME,
    PDF_MIME,
    fixture_bytes,
    handmade_docx,
)

SETTINGS = make_settings()
PDF = fixture_bytes("resume_standard.pdf")
DOCX = fixture_bytes("resume_template.docx")


def _reject(data: bytes, filename: str | None, declared: str | None = None, **overrides: object):
    settings = make_settings(**overrides) if overrides else SETTINGS
    with pytest.raises(UploadRejectedError) as exc_info:
        validate_upload(data, filename=filename, declared_type=declared, settings=settings)
    return exc_info.value


# --- filenames -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("resume.pdf", "resume.pdf"),
        ("../../../etc/passwd.pdf", "passwd.pdf"),
        ("..\\..\\Windows\\System32\\cv.pdf", "cv.pdf"),
        ("C:\\Users\\asha\\My CV.pdf", "My CV.pdf"),
        ("cv\u202efdp.exe", "cvfdp.exe"),  # right-to-left override removed
        ("a\x00b\x1fc.pdf", "abc.pdf"),
        ('in<va>l:id"|?*.pdf', "in_va_l_id____.pdf"),
        ("   .hidden.pdf", "hidden.pdf"),
        ("", "document"),
        (None, "document"),
        ("....", "document"),
        ("\uff32ésumé.pdf", "Résumé.pdf"),  # NFKC: fullwidth R
    ],
)
def test_sanitize_filename(raw: str | None, expected: str) -> None:
    assert sanitize_filename(raw) == expected


def test_long_filename_keeps_extension_and_byte_limit() -> None:
    name = sanitize_filename("é" * 300 + ".pdf")
    assert name.endswith(".pdf")
    assert len(name.encode("utf-8")) <= 255


# --- accepted ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "filename", "declared", "file_type"),
    [
        (PDF, "cv.pdf", PDF_MIME, FileType.PDF),
        (PDF, "CV.PDF", None, FileType.PDF),
        (PDF, "cv.pdf", "application/octet-stream", FileType.PDF),
        (DOCX, "cv.docx", DOCX_MIME, FileType.DOCX),
        (DOCX, "cv.docx", "application/zip", FileType.DOCX),
    ],
)
def test_valid_uploads(
    data: bytes, filename: str, declared: str | None, file_type: FileType
) -> None:
    upload = validate_upload(data, filename=filename, declared_type=declared, settings=SETTINGS)
    assert upload.file_type is file_type
    assert upload.size == len(data)
    assert len(upload.sha256) == 64


# --- rejected ---------------------------------------------------------------------


def test_empty_file() -> None:
    assert _reject(b"", "cv.pdf").code is ErrorCode.EMPTY_FILE


def test_oversized_file() -> None:
    error = _reject(PDF, "cv.pdf", upload_max_bytes=4096)
    assert error.code is ErrorCode.FILE_TOO_LARGE
    assert error.status_code == 413


@pytest.mark.parametrize("filename", ["cv.txt", "cv.exe", "cv", "cv.pdf.exe", "cv.doc", "cv.html"])
def test_unsupported_extensions(filename: str) -> None:
    error = _reject(PDF, filename)
    assert error.code is ErrorCode.UNSUPPORTED_FILE_TYPE
    assert error.status_code == 415


def test_pdf_content_with_docx_extension_is_a_mismatch() -> None:
    assert _reject(PDF, "cv.docx").code is ErrorCode.FILE_TYPE_MISMATCH


def test_docx_content_with_pdf_extension_is_a_mismatch() -> None:
    assert _reject(DOCX, "cv.pdf").code is ErrorCode.FILE_TYPE_MISMATCH


@pytest.mark.parametrize("declared", ["image/png", "text/html", "application/x-msdownload"])
def test_declared_type_must_agree_with_content(declared: str) -> None:
    assert _reject(PDF, "cv.pdf", declared).code is ErrorCode.FILE_TYPE_MISMATCH


@pytest.mark.parametrize(
    "data",
    [
        b"MZ\x90\x00" + b"\x00" * 200,  # Windows executable renamed to .pdf
        b"<html><script>alert(1)</script></html>",
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 64,
        b"PK\x03\x04 not really a zip",
    ],
)
def test_non_documents_renamed_to_pdf(data: bytes) -> None:
    assert _reject(data, "cv.pdf").code is ErrorCode.UNSUPPORTED_FILE_TYPE


def test_legacy_doc_and_encrypted_office_files() -> None:
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512
    error = _reject(ole, "cv.docx")
    assert error.code is ErrorCode.UNSUPPORTED_FILE_TYPE
    assert "Legacy .doc" in error.message


def test_macro_enabled_document_is_not_a_docx() -> None:
    docm = handmade_docx(content_type=DOCM_MAIN)
    assert _reject(docm, "cv.docx").code is ErrorCode.UNSUPPORTED_FILE_TYPE


def test_zip_bomb_docx_is_refused() -> None:
    bomb = handmade_docx(extra={"word/media/padding.bin": b"\x00" * (8 * 1024 * 1024)})
    error = _reject(bomb, "cv.docx", docx_max_compression_ratio=50)
    assert error.code is ErrorCode.FILE_TOO_LARGE
    assert "expands" in error.message


def test_docx_with_too_much_uncompressed_data() -> None:
    big = handmade_docx(extra={"word/media/a.bin": b"x" * (3 * 1024 * 1024)})
    error = _reject(
        big,
        "cv.docx",
        docx_max_uncompressed_bytes=2 * 1024 * 1024,
        docx_max_compression_ratio=10_000,
    )
    assert error.code is ErrorCode.FILE_TOO_LARGE


def test_docx_with_too_many_entries() -> None:
    many = handmade_docx(extra={f"word/x{i}.xml": b"<x/>" for i in range(30)})
    assert _reject(many, "cv.docx", docx_max_entries=10).code is ErrorCode.DOCUMENT_CORRUPTED
