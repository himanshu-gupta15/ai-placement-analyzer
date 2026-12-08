"""Optional OCR behind a small interface.

The MVP ships without OCR (``OCR_PROVIDER=none``): scanned PDFs fail with
``OCR_REQUIRED`` and a clear message. To add OCR, implement `OcrEngine`
(e.g. Tesseract via pytesseract, or a cloud OCR API), add a value to
``OcrProvider`` and return it from `create_ocr_engine`. Documents that already
failed with ``OCR_REQUIRED`` are stored as not retryable; after enabling an
engine, users upload them again (an operator could also reset them in SQL).
"""

from __future__ import annotations

from typing import Protocol

from app.core.config import OcrProvider, Settings


class OcrEngine(Protocol):
    name: str

    @property
    def enabled(self) -> bool: ...

    def recognize(self, png: bytes, *, page_number: int) -> str:
        """Return the text of one rendered page image (synchronous; runs in a thread)."""


class NoOcr:
    name = "none"

    @property
    def enabled(self) -> bool:
        return False

    def recognize(self, png: bytes, *, page_number: int) -> str:  # pragma: no cover
        raise RuntimeError("OCR is disabled")


def create_ocr_engine(settings: Settings) -> OcrEngine:
    if settings.ocr_provider is OcrProvider.NONE:
        return NoOcr()
    raise NotImplementedError(settings.ocr_provider)  # pragma: no cover
