"""Deterministic requirement -> resume skill matching.

Per skill (docs/SCORING.md §2):

* **matched**: the skill, an alias, or a skill that implies it (PostgreSQL ⇒
  SQL) is *demonstrated*: it appears in experience, projects, certifications
  or achievements.
* **partial**: it is only *listed* (skills section, summary, coursework); or a
  sibling in the same family is present (MySQL for PostgreSQL); or only vector
  retrieval found related resume content (similarity ≥ the configured floor).
* **missing**: none of the above.
* **unverifiable**: soft skills, and requirements naming nothing checkable
  (excluded from score denominators, never counted as failures).

"A or B" (and "A / B") requirements are satisfied by the better alternative;
"A and B" are two skills. Each skill is scored once: required requirements are
processed first, then preferred, then "tool" mentions (counted as preferred),
and a skill already scored is not counted again. Everything here
is a pure function of the resume text, its sections, the requirement list,
the taxonomy and the retrieved chunks: no LLM is involved.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from app.ai.analysis.evidence import DEMONSTRATED_SECTIONS, ResumeEvidence
from app.ai.analysis.types import EvidenceItem, RequirementInput, SkillResult
from app.ai.skills.taxonomy import Mention, SkillDef, Taxonomy
from app.models.enums import MatchMethod, MatchStatus, RequirementCategory, RequirementType

SKILL_CATEGORIES = {
    RequirementCategory.REQUIRED_SKILL.value: RequirementType.REQUIRED,
    RequirementCategory.PREFERRED_SKILL.value: RequirementType.PREFERRED,
    # A tool the JD names without saying whether it is required.
    RequirementCategory.TOOL.value: RequirementType.PREFERRED,
    RequirementCategory.SOFT_SKILL.value: RequirementType.SOFT,
}
_CATEGORY_ORDER = {
    RequirementCategory.REQUIRED_SKILL.value: 0,
    RequirementCategory.PREFERRED_SKILL.value: 1,
    RequirementCategory.TOOL.value: 2,
    RequirementCategory.SOFT_SKILL.value: 3,
}
# Text between two skill mentions that makes them alternatives: "A or B", "A / B",
# "A, or other B".
_ALTERNATIVE_GAP = re.compile(r"^\s*,?\s*(?:or|/)(?:\s+(?:other|another|similar))?\s*$", re.I)
_SOFT = re.compile(
    r"\b(communicat\w*|teamwork|team player|collaborat\w*|ownership|leadership|attitude|"
    r"problem[- ]solving|curious|curiosity|self[- ]starter|motivated|passion\w*|detail[- ]oriented|"
    r"interpersonal|work ethic|adaptab\w*|time management|relocat\w*|travel|shifts?)\b",
    re.I,
)
_MAX_TERM_WORDS = 3
_RANK = {MatchStatus.MATCHED: 3, MatchStatus.PARTIAL: 2, MatchStatus.MISSING: 1}
MAX_EVIDENCE = 3


def _semantic_evidence(
    chunks: Sequence[dict[str, Any]], min_similarity: float
) -> list[EvidenceItem]:
    """Vector hits in demonstrated sections, strong enough to count as related content."""
    demonstrated = {s.value for s in DEMONSTRATED_SECTIONS}
    items = []
    for chunk in chunks:
        similarity = chunk.get("similarity")
        if (
            similarity is None
            or similarity < min_similarity
            or "vector" not in chunk.get("methods", [])
            or chunk.get("section_type") not in demonstrated
        ):
            continue
        content: str = chunk["content"]
        quote = content[:300]
        items.append(
            EvidenceItem(
                quote=quote,
                section_type=chunk.get("section_type"),
                char_start=int(chunk["char_start"]),
                char_end=int(chunk["char_start"]) + len(quote),
                page=chunk.get("page_start"),
                strength="semantic",
                similarity=float(similarity),
            )
        )
    return items


def _best_first(items: list[EvidenceItem]) -> list[EvidenceItem]:
    order = {"demonstrated": 0, "listed": 1, "semantic": 2}
    unique: dict[tuple[int, int], EvidenceItem] = {}
    for item in sorted(items, key=lambda i: (order[i.strength], i.char_start)):
        unique.setdefault((item.char_start, item.char_end), item)
    return list(unique.values())[:MAX_EVIDENCE]


class SkillMatcher:
    def __init__(
        self, evidence: ResumeEvidence, taxonomy: Taxonomy, *, min_similarity: float
    ) -> None:
        self._evidence = evidence
        self._taxonomy = taxonomy
        self._min_similarity = min_similarity

    def match_all(
        self,
        requirements: Sequence[RequirementInput],
        retrieved: dict[str, list[dict[str, Any]]] | None = None,
    ) -> list[SkillResult]:
        results: list[SkillResult] = []
        seen: set[str] = set()
        ordered = sorted(
            requirements, key=lambda r: (_CATEGORY_ORDER.get(r.category, 9), r.order_index)
        )
        for requirement in ordered:
            requirement_type = SKILL_CATEGORIES.get(requirement.category)
            if requirement_type is None:
                continue  # experience / education / responsibility: other components
            chunks = (retrieved or {}).get(requirement.id, [])
            for result in self.match(requirement, requirement_type, chunks, seen=seen):
                results.append(result)
        return results

    def _skill_groups(self, requirement: RequirementInput) -> list[list[SkillDef]]:
        """Skills a requirement names, grouped into alternatives ("A or B" = one group)."""
        text = requirement.text
        mentions: list[Mention] = []
        for mention in self._taxonomy.find(text):
            if mention.key not in [m.key for m in mentions]:
                mentions.append(mention)
        groups: list[list[str]] = []
        for i, mention in enumerate(mentions):
            gap = text[mentions[i - 1].end : mention.start] if i else ""
            if i and _ALTERNATIVE_GAP.match(gap):
                groups[-1].append(mention.key)
            else:
                groups.append([mention.key])
        named = self._taxonomy.resolve(requirement.normalized_skill)
        if named and not any(named.key in g for g in groups):
            groups.insert(0, [named.key])
        return [[self._taxonomy.skills[k] for k in g] for g in groups]

    def match(
        self,
        requirement: RequirementInput,
        requirement_type: RequirementType,
        chunks: Sequence[dict[str, Any]] = (),
        *,
        seen: set[str] | None = None,
    ) -> list[SkillResult]:
        seen = set() if seen is None else seen
        label = requirement.normalized_skill or requirement.text
        if requirement_type is RequirementType.SOFT:
            return [
                self._result(
                    requirement,
                    requirement_type,
                    label,
                    None,
                    MatchStatus.UNVERIFIABLE,
                    MatchMethod.NONE,
                    [],
                    "Soft skills can't be verified from a resume, so they don't affect the score.",
                )
            ]
        semantic = _semantic_evidence(chunks, self._min_similarity)
        groups = self._skill_groups(requirement)
        if not groups:
            if requirement.category == RequirementCategory.TOOL.value:
                return []  # an unknown tool tag adds nothing the requirements don't say
            key = f"term:{(requirement.normalized_skill or requirement.text).casefold()}"
            if key in seen:
                return []
            seen.add(key)
            return [self._unknown(requirement, requirement_type, label, semantic)]
        results = []
        for group in groups:
            if any(skill.key in seen for skill in group):
                continue  # already scored by an earlier (stronger) requirement
            seen.update(skill.key for skill in group)
            options = [self._skill(requirement, requirement_type, s, semantic) for s in group]
            # The best alternative wins; on a tie, the one listed first.
            _, best = max(
                enumerate(options), key=lambda pair: (_RANK.get(pair[1].status, 0), -pair[0])
            )
            if len(group) > 1:
                best.alternatives = [s.name for s in group]
                best.skill = " or ".join(s.name for s in group)
            results.append(best)
        return results

    def _skill(
        self,
        requirement: RequirementInput,
        requirement_type: RequirementType,
        skill: SkillDef,
        semantic: list[EvidenceItem],
    ) -> SkillResult:
        direct = self._evidence.for_skill(skill.key)
        implied: list[EvidenceItem] = []
        for source in sorted(self._taxonomy.implied_by(skill.key)):
            source_name = self._taxonomy.skills[source].name
            implied += [
                item.model_copy(update={"via": source_name})
                for item in self._evidence.for_skill(source)
            ]
        found = direct + implied
        demonstrated = [i for i in found if i.strength == "demonstrated"]
        listed = [i for i in found if i.strength == "listed"]
        method = self._method(skill, direct, implied)

        if demonstrated:
            via = demonstrated[0].via
            reason = f"{skill.name} is shown in your {demonstrated[0].section_type} section" + (
                f" (through {via})." if via else "."
            )
            return self._result(
                requirement, requirement_type, skill.name, skill.key, MatchStatus.MATCHED,
                method, _best_first(demonstrated + listed), reason,
            )  # fmt: skip
        if listed:
            return self._result(
                requirement, requirement_type, skill.name, skill.key, MatchStatus.PARTIAL,
                method, _best_first(listed),
                f"{skill.name} is listed, but no experience or project shows it in use.",
            )  # fmt: skip
        for sibling in self._taxonomy.siblings(skill.key):
            related = self._evidence.for_skill(sibling)
            if related:
                name = self._taxonomy.skills[sibling].name
                return self._result(
                    requirement, requirement_type, skill.name, skill.key, MatchStatus.PARTIAL,
                    MatchMethod.FAMILY,
                    _best_first([i.model_copy(update={"via": name}) for i in related]),
                    f"{skill.name} isn't mentioned, but the related {name} is.",
                )  # fmt: skip
        if semantic:
            best = max(i.similarity or 0.0 for i in semantic)
            return self._result(
                requirement, requirement_type, skill.name, skill.key, MatchStatus.PARTIAL,
                MatchMethod.SEMANTIC, _best_first(semantic),
                f"{skill.name} isn't named, but related work was found (similarity {best:.2f}).",
                similarity=best,
            )  # fmt: skip
        return self._result(
            requirement, requirement_type, skill.name, skill.key, MatchStatus.MISSING,
            MatchMethod.NONE, [], f"No mention of {skill.name} or a related skill was found.",
        )  # fmt: skip

    def _unknown(
        self,
        requirement: RequirementInput,
        requirement_type: RequirementType,
        label: str,
        semantic: list[EvidenceItem],
    ) -> SkillResult:
        """A requirement naming no skill the taxonomy knows."""
        term = (requirement.normalized_skill or "").strip()
        if len(term.split()) > _MAX_TERM_WORDS:
            term = ""  # a sentence, not a skill name: no exact-term check
        if not term and _SOFT.search(requirement.text):
            return self._result(
                requirement, requirement_type, label, None, MatchStatus.UNVERIFIABLE,
                MatchMethod.NONE, [],
                "This is a soft skill or condition that can't be verified from a resume.",
            )  # fmt: skip
        if term:
            found = self._evidence.for_term(term)
            demonstrated = [i for i in found if i.strength == "demonstrated"]
            if demonstrated:
                return self._result(
                    requirement, requirement_type, term, None, MatchStatus.MATCHED,
                    MatchMethod.EXACT, _best_first(found),
                    f"{term} is shown in your {demonstrated[0].section_type} section.",
                )  # fmt: skip
            if found:
                return self._result(
                    requirement, requirement_type, term, None, MatchStatus.PARTIAL,
                    MatchMethod.EXACT, _best_first(found),
                    f"{term} is listed, but no experience or project shows it in use.",
                )  # fmt: skip
        if semantic:
            best = max(i.similarity or 0.0 for i in semantic)
            return self._result(
                requirement, requirement_type, label, None, MatchStatus.PARTIAL,
                MatchMethod.SEMANTIC, _best_first(semantic),
                f"Related work was found (similarity {best:.2f}).", similarity=best,
            )  # fmt: skip
        if term:
            return self._result(
                requirement, requirement_type, term, None, MatchStatus.MISSING,
                MatchMethod.NONE, [], f"No mention of {term} was found.",
            )  # fmt: skip
        return self._result(
            requirement, requirement_type, label, None, MatchStatus.UNVERIFIABLE,
            MatchMethod.NONE, [],
            "This requirement names no specific skill that can be checked in a resume.",
        )  # fmt: skip

    @staticmethod
    def _method(
        skill: SkillDef, direct: list[EvidenceItem], implied: list[EvidenceItem]
    ) -> MatchMethod:
        if direct:
            quotes = " ".join(i.quote for i in direct).casefold()
            return MatchMethod.EXACT if skill.name.casefold() in quotes else MatchMethod.ALIAS
        return MatchMethod.ALIAS if implied else MatchMethod.NONE

    @staticmethod
    def _result(
        requirement: RequirementInput,
        requirement_type: RequirementType,
        skill: str,
        skill_key: str | None,
        status: MatchStatus,
        method: MatchMethod,
        evidence: list[EvidenceItem],
        reason: str,
        *,
        similarity: float | None = None,
    ) -> SkillResult:
        return SkillResult(
            requirement_id=requirement.id,
            requirement_text=requirement.text,
            skill=skill[:120],
            skill_key=skill_key,
            requirement_type=requirement_type,
            status=status,
            method=method,
            evidence=evidence,
            similarity=similarity,
            reason=reason,
        )
