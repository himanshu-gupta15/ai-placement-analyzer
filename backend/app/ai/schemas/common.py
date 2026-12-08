from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Provenance = Literal["explicit", "inferred"]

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

    evidence: str = Field(description=EVIDENCE_DESCRIPTION, max_length=600)
    provenance: Provenance = Field(default="explicit", description=PROVENANCE_DESCRIPTION)


class EvidenceSpan(BaseModel):
    """Where a quote was found in the normalized text (filled in by verification)."""

    quote: str
    char_start: int
    char_end: int
    page: int | None
