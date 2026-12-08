"""Validation for multipart form fields (Pydantic types reused from the schemas)."""

from __future__ import annotations

from typing import Any

from fastapi.exceptions import RequestValidationError
from pydantic import TypeAdapter, ValidationError


def validate_form_field(adapter: TypeAdapter[Any], value: str | None, field: str) -> Any:
    if value is None or not value.strip():
        return None
    try:
        return adapter.validate_python(value)
    except ValidationError as exc:
        raise RequestValidationError(
            [{**error, "loc": ("body", field)} for error in exc.errors(include_input=False)]
        ) from exc
