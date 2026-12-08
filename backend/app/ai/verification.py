"""Check model output against the document before anything is stored.

Every item must carry an evidence quote that is found in the normalized text;
otherwise it is dropped (the model may have invented it). Located quotes are
replaced by spans with character offsets and page numbers. Free-form values
that should be copied from the document (emails, names, links, skills,
technologies, job titles) are kept only if they occur in it. An "explicit"
skill whose name is not inside its own quote is downgraded to "inferred".

The resulting stats are stored with the document so reviewers can see how
much the guard removed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.ai.schemas.common import Evidenced
from app.ai.schemas.job import SCHEMA_VERSION as JOB_SCHEMA_VERSION
from app.ai.schemas.job import JobExtraction, JobRequirementItem
from app.ai.schemas.resume import SCHEMA_VERSION as RESUME_SCHEMA_VERSION
from app.ai.schemas.resume import ResumeExtraction
from app.documents.evidence import EvidenceIndex

_NON_DIGITS = re.compile(r"\D")


@dataclass(slots=True)
class VerificationStats:
    kept: int = 0
    dropped: dict[str, int] = field(default_factory=dict)
    downgraded_to_inferred: int = 0
    cleared_fields: list[str] = field(default_factory=list)

    def drop(self, where: str) -> None:
        self.dropped[where] = self.dropped.get(where, 0) + 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "kept": self.kept,
            "dropped": self.dropped,
            "dropped_total": sum(self.dropped.values()),
            "downgraded_to_inferred": self.downgraded_to_inferred,
            "cleared_fields": self.cleared_fields,
        }


class _Verifier:
    def __init__(self, index: EvidenceIndex, text: str) -> None:
        self.index = index
        self.stats = VerificationStats()
        self._digits = _NON_DIGITS.sub("", text)

    def item(self, item: Evidenced, where: str) -> dict[str, Any] | None:
        located = self.index.locate(item.evidence)
        if located is None:
            self.stats.drop(where)
            return None
        data = item.model_dump(mode="json")
        data["evidence"] = located.as_dict(item.evidence)
        self.stats.kept += 1
        return data

    def present(self, value: str | None, field_name: str) -> str | None:
        if value is None or not value.strip():
            return None
        if self.index.contains(value):
            return value
        self.stats.cleared_fields.append(field_name)
        return None

    def present_list(self, values: list[str], where: str) -> list[str]:
        kept: list[str] = []
        seen: set[str] = set()
        for value in values:
            key = value.strip().casefold()
            if not key or key in seen:
                continue
            if self.index.contains(value):
                kept.append(value.strip())
                seen.add(key)
            else:
                self.stats.drop(where)
        return kept

    def phone(self, value: str | None) -> str | None:
        digits = _NON_DIGITS.sub("", value or "")
        if len(digits) >= 7 and digits in self._digits:
            return value
        if value:
            self.stats.cleared_fields.append("personal_info.phone")
        return None

    def link(self, value: str) -> bool:
        bare = re.sub(r"^https?://(www\.)?", "", value.strip()).rstrip("/")
        return bool(bare) and (self.index.contains(value) or self.index.contains(bare))


def verify_resume(
    extraction: ResumeExtraction, index: EvidenceIndex, text: str
) -> tuple[dict[str, Any], VerificationStats]:
    v = _Verifier(index, text)
    info = extraction.personal_info
    personal = {
        "full_name": v.present(info.full_name, "personal_info.full_name"),
        "email": v.present(info.email, "personal_info.email"),
        "phone": v.phone(info.phone),
        "location": v.present(info.location, "personal_info.location"),
        "links": [link for link in dict.fromkeys(info.links) if v.link(link)][:20],
    }

    def skills(items: list[Any], where: str) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        seen: set[str] = set()
        for skill in items:
            key = skill.name.strip().casefold()
            if not key or key in seen:
                continue
            data = v.item(skill, where)
            if data is None:
                continue
            span = data["evidence"]
            quote_text = text[span["char_start"] : span["char_end"]].casefold()
            if data["provenance"] == "explicit" and key not in quote_text:
                data["provenance"] = "inferred"
                v.stats.downgraded_to_inferred += 1
            seen.add(key)
            result.append(data)
        return result

    experience: list[dict[str, Any]] = []
    for entry in extraction.experience:
        data = v.item(entry, "experience")
        if data is None:
            continue
        data["responsibilities"] = [
            r
            for r in (v.item(r, "experience.responsibilities") for r in entry.responsibilities)
            if r
        ]
        data["technologies"] = v.present_list(entry.technologies, "experience.technologies")
        experience.append(data)

    projects: list[dict[str, Any]] = []
    for project in extraction.projects:
        data = v.item(project, "projects")
        if data is None:
            continue
        data["technologies"] = v.present_list(project.technologies, "projects.technologies")
        projects.append(data)

    def simple(items: list[Any], where: str) -> list[dict[str, Any]]:
        return [d for d in (v.item(i, where) for i in items) if d is not None]

    verified = {
        "schema_version": RESUME_SCHEMA_VERSION,
        "personal_info": personal,
        "education": simple(extraction.education, "education"),
        "experience": experience,
        "technical_skills": skills(extraction.technical_skills, "technical_skills"),
        "soft_skills": skills(extraction.soft_skills, "soft_skills"),
        "projects": projects,
        "certifications": simple(extraction.certifications, "certifications"),
        "achievements": simple(extraction.achievements, "achievements"),
        "responsibilities": simple(extraction.responsibilities, "responsibilities"),
    }
    return verified, v.stats


JOB_LISTS = (
    "required_skills",
    "preferred_skills",
    "responsibilities",
    "experience_requirements",
    "education_requirements",
    "tools",
    "soft_skills",
)


def verify_job(
    extraction: JobExtraction, index: EvidenceIndex, text: str
) -> tuple[dict[str, Any], VerificationStats]:
    v = _Verifier(index, text)
    verified: dict[str, Any] = {
        "schema_version": JOB_SCHEMA_VERSION,
        "title": v.present(extraction.title, "title"),
        "company_name": v.present(extraction.company_name, "company_name"),
        "location": v.present(extraction.location, "location"),
        "experience_level": extraction.experience_level,
    }
    for name in JOB_LISTS:
        items: list[JobRequirementItem] = getattr(extraction, name)
        kept: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in items:
            key = item.text.strip().casefold()
            if not key or key in seen:
                continue
            data = v.item(item, name)
            if data is None:
                continue
            if item.skill and not index.contains(item.skill):
                data["skill"] = None
            seen.add(key)
            kept.append(data)
        verified[name] = kept
    return verified, v.stats
