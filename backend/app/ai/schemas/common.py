from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Provenance = Literal["explicit", "inferred"]

MAX_EVIDENCE_CHARS = 600

EVIDENCE_DESCRIPTION = (
    "A short verbatim quote copied exactly from the document that supports this item "
    "(at most one or two lines). Never paraphrase."
)
PROVENANCE_DESCRIPTION = (
    "'explicit' if the document states this directly; 'inferred' if it is a reasonable "
    "conclusion from what the document says (e.g. a soft skill shown by an activity)."
)


class Evidenced(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    evidence: str = Field(description=EVIDENCE_DESCRIPTION, max_length=MAX_EVIDENCE_CHARS)
    provenance: Provenance = Field(default="explicit", description=PROVENANCE_DESCRIPTION)

    @field_validator("evidence", mode="before")
    @classmethod
    def _clip_long_quote(cls, value: Any) -> Any:
        """Keep the start of an over-long quote instead of rejecting the whole answer.

        The start of a verbatim quote is still verbatim, and verification still has to
        find it in the document, so this cannot let an invented item through.
        """
        if isinstance(value, str) and len(value.strip()) > MAX_EVIDENCE_CHARS:
            return value.strip()[:MAX_EVIDENCE_CHARS].rstrip()
        return value


class EvidenceSpan(BaseModel):
    """Where a quote was found in the normalized text (filled in by verification)."""

    quote: str
    char_start: int
    char_end: int
    page: int | None
