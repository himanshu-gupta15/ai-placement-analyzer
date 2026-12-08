"""Skill taxonomy: canonical skills, aliases, families and implications.

Loaded once from `taxonomy.yaml`. Matching is whole-term (so "Java" never
matches "JavaScript", "C" never matches "C++", "Go" never matches "Google"),
case-insensitive unless an entry is marked `case_sensitive`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import yaml

_PATH = Path(__file__).with_name("taxonomy.yaml")
_BEFORE = r"(?<![\w+#.])"
_AFTER = r"(?![\w+#]|\.[A-Za-z])"


@dataclass(frozen=True, slots=True)
class SkillDef:
    key: str
    name: str
    aliases: tuple[str, ...]
    family: str | None
    implies: tuple[str, ...]
    case_sensitive: bool = False

    @property
    def terms(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


@dataclass(frozen=True, slots=True)
class Mention:
    key: str
    start: int
    end: int
    surface: str


def _fold(term: str) -> str:
    return " ".join(term.casefold().split())


@dataclass
class Taxonomy:
    version: str
    skills: dict[str, SkillDef]
    _by_term: dict[str, str] = field(default_factory=dict)
    _by_exact: dict[str, str] = field(default_factory=dict)
    _pattern_ci: re.Pattern[str] | None = None
    _pattern_cs: re.Pattern[str] | None = None
    _implied_by: dict[str, frozenset[str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        ci_terms: list[str] = []
        cs_terms: list[str] = []
        for skill in self.skills.values():
            for term in skill.terms:
                if skill.case_sensitive:
                    self._by_exact[term] = skill.key
                    cs_terms.append(term)
                else:
                    self._by_term.setdefault(_fold(term), skill.key)
                    ci_terms.append(term)
        self._pattern_ci = _alternation(ci_terms, re.IGNORECASE)
        self._pattern_cs = _alternation(cs_terms, 0)
        # Transitive closure of `implies`, inverted: key -> skills whose evidence shows key.
        implied: dict[str, set[str]] = {k: set() for k in self.skills}
        for key in self.skills:
            for target in self._closure(key):
                implied[target].add(key)
        self._implied_by = {k: frozenset(v) for k, v in implied.items()}

    def _closure(self, key: str) -> set[str]:
        seen: set[str] = set()
        stack = list(self.skills[key].implies)
        while stack:
            current = stack.pop()
            if current in seen or current not in self.skills:
                continue
            seen.add(current)
            stack.extend(self.skills[current].implies)
        return seen

    def get(self, key: str) -> SkillDef | None:
        return self.skills.get(key)

    def resolve(self, name: str | None) -> SkillDef | None:
        """The skill a name or alias refers to, if the taxonomy knows it."""
        if not name or not name.strip():
            return None
        exact = self._by_exact.get(name.strip())
        if exact:
            return self.skills[exact]
        key = self._by_term.get(_fold(name))
        if key:
            return self.skills[key]
        mentions = self.find(name)
        # A short label that is exactly one known skill ("Python 3", "React.js").
        if len(mentions) == 1 and len(name.strip()) <= len(mentions[0].surface) + 4:
            return self.skills[mentions[0].key]
        return None

    def find(self, text: str) -> list[Mention]:
        """Every skill mention in `text`, in order (longest alias wins at a position)."""
        found: list[Mention] = []
        for pattern, exact in ((self._pattern_ci, False), (self._pattern_cs, True)):
            if pattern is None:
                continue
            for match in pattern.finditer(text):
                surface = match.group(0)
                key = self._by_exact.get(surface) if exact else self._by_term.get(_fold(surface))
                if key:
                    found.append(Mention(key, match.start(), match.end(), surface))
        found.sort(key=lambda m: (m.start, -(m.end - m.start)))
        result: list[Mention] = []
        last_end = -1
        for mention in found:
            if mention.start >= last_end:
                result.append(mention)
                last_end = mention.end
        return result

    def implied_by(self, key: str) -> frozenset[str]:
        """Skills whose evidence also demonstrates `key` (Next.js -> React -> JavaScript)."""
        return self._implied_by.get(key, frozenset())

    def siblings(self, key: str) -> list[str]:
        skill = self.skills.get(key)
        if skill is None or skill.family is None:
            return []
        return [k for k, s in self.skills.items() if s.family == skill.family and k != key]


def _alternation(terms: list[str], flags: int) -> re.Pattern[str] | None:
    if not terms:
        return None
    unique = sorted(set(terms), key=len, reverse=True)
    body = "|".join(re.escape(t).replace(r"\ ", r"\s+") for t in unique)
    return re.compile(f"{_BEFORE}(?:{body}){_AFTER}", flags)


def _parse(data: dict[str, Any]) -> Taxonomy:
    skills: dict[str, SkillDef] = {}
    for raw in data["skills"]:
        key = str(raw["key"])
        if key in skills:
            raise ValueError(f"duplicate skill key: {key}")
        skills[key] = SkillDef(
            key=key,
            name=str(raw["name"]),
            aliases=tuple(str(a) for a in raw.get("aliases", [])),
            family=raw.get("family"),
            implies=tuple(str(i) for i in raw.get("implies", [])),
            case_sensitive=bool(raw.get("case_sensitive", False)),
        )
    for skill in skills.values():
        for target in skill.implies:
            if target not in skills:
                raise ValueError(f"{skill.key} implies unknown skill {target}")
    return Taxonomy(version=str(data["version"]), skills=skills)


@cache
def get_taxonomy() -> Taxonomy:
    with _PATH.open(encoding="utf-8") as handle:
        return _parse(yaml.safe_load(handle))
