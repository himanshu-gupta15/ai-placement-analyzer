"""Storage key generation and validation.

Format: ``users/<user uuid>/<kind>/<32 hex chars>``. The random part comes from
``uuid4``; nothing user-controlled ever appears in a key, which rules out path
traversal, collisions between users and guessable names. `validate_key` is
re-checked by every backend before any I/O (defence in depth).
"""

from __future__ import annotations

import re
import uuid
from enum import StrEnum


class DocumentKind(StrEnum):
    RESUME = "resumes"
    JOB_DESCRIPTION = "jobs"


class InvalidStorageKeyError(ValueError):
    pass


_KEY_RE = re.compile(
    r"^users/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/"
    r"(resumes|jobs)/[0-9a-f]{32}$"
)


def new_storage_key(user_id: uuid.UUID, kind: DocumentKind) -> str:
    return f"users/{user_id}/{kind.value}/{uuid.uuid4().hex}"


def validate_key(key: str) -> str:
    if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
        raise InvalidStorageKeyError("invalid storage key")
    return key


def key_owner(key: str) -> uuid.UUID:
    return uuid.UUID(validate_key(key).split("/")[1])
