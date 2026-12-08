from __future__ import annotations

from fastapi import status

from app.core.errors import AppError, ErrorCode


class UploadRejectedError(AppError):
    """The upload was refused before anything was stored."""

    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    code = ErrorCode.UNSUPPORTED_FILE_TYPE
    message = "This file can't be uploaded."


class DocumentExtractionError(Exception):
    """Text could not be extracted for a reason retrying will not fix.

    `message` is shown to the user, so it must be safe and actionable.
    """

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


ENCRYPTED_MESSAGE = (
    "This PDF is password-protected. Remove the password (e.g. print it to a new PDF) "
    "and upload it again."
)
CORRUPTED_MESSAGE = "This file appears to be damaged and can't be read. Try exporting it again."
SCANNED_MESSAGE = (
    "This PDF looks like a scanned image, so it has no selectable text. Upload a PDF "
    "exported from your editor (Word, Google Docs, LaTeX) or a DOCX file."
)
NO_TEXT_MESSAGE = "We couldn't find any text in this document."
