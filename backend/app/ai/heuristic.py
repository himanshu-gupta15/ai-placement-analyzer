"""Deterministic rule-based extractor used when ``LLM_PROVIDER=fake``.

It lets development and tests run the full pipeline offline. It is not meant
to rival an LLM: it reads clearly-headed sections line by line, and every value
it returns is copied from the document (so it can never invent anything and
its evidence always verifies).
"""

from __future__ import annotations

import re

from app.ai.prompts.extraction import (
    JOB_EXTRACTION_PROMPT_VERSION,
    RESUME_EXTRACTION_PROMPT_VERSION,
)
from app.ai.schemas.job import ExperienceLevelLiteral, JobExtraction, JobRequirementItem
from app.ai.schemas.resume import (
    Achievement,
    Certification,
    EducationEntry,
    ExperienceEntry,
    PersonalInfo,
    Project,
    Responsibility,
    ResumeExtraction,
    Skill,
)
from app.documents.sections import Section, split_sections
from app.models.enums import SectionType

HEURISTIC_VERSION = "heuristic-v1"

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?:\+?\d[\d\s().-]{7,}\d)")
_URL = re.compile(r"(?:https?://|www\.)\S+|(?:linkedin\.com|github\.com)/\S+", re.I)
_DATE_RANGE = re.compile(
    r"((?:[A-Z][a-z]{2,8}\.?\s+)?\d{4})\s*(?:-|–|—|to)\s*((?:[A-Z][a-z]{2,8}\.?\s+)?\d{4}|Present|Current|Now)",
    re.I,
)
_DEGREE = re.compile(
    r"\b(B\.?\s?Tech|B\.?\s?E\.?|B\.?\s?Sc|B\.?\s?S\.?|B\.?\s?A\.?|BCA|MCA|M\.?\s?Tech|M\.?\s?E\.?|"
    r"M\.?\s?Sc|M\.?\s?S\.?|MBA|Ph\.?\s?D|Bachelor(?:'s)?|Master(?:'s)?|Diploma|"
    r"Associate(?:'s)?|Higher Secondary|Senior Secondary|Class (?:X|XII)|HSC|SSC)\b",
    re.I,
)
_INSTITUTION = re.compile(r"\b(University|College|Institute|School|Academy|IIT|NIT|IIIT)\b", re.I)
_GRADE = re.compile(
    r"\b(?:CGPA|GPA|Percentage|Grade)\s*[:\-]?\s*([\d.]+\s*(?:/\s*[\d.]+|%)?)", re.I
)
_YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?(?:years?|yrs?)", re.I)
_SPLIT_SKILLS = re.compile(r"\s*[,;|•·/]\s*|\s+and\s+")
_BULLET = "• "
_SOFT_SKILLS = (
    "communication",
    "leadership",
    "teamwork",
    "team player",
    "problem solving",
    "problem-solving",
    "collaboration",
    "time management",
    "adaptability",
    "mentoring",
    "critical thinking",
    "ownership",
    "presentation",
)
_KNOWN_TOOLS = (
    "Git",
    "GitHub",
    "GitLab",
    "Jira",
    "Docker",
    "Kubernetes",
    "AWS",
    "GCP",
    "Azure",
    "Jenkins",
    "Terraform",
    "Linux",
    "Postman",
    "Figma",
    "Kafka",
    "Redis",
    "PostgreSQL",
    "MySQL",
    "MongoDB",
    "Airflow",
    "Tableau",
    "Excel",
    "Grafana",
    "Prometheus",
)


def _lines(section: Section) -> list[str]:
    return [line.strip() for line in section.content.split("\n") if line.strip()]


def _is_bullet(line: str) -> bool:
    return line.startswith(_BULLET)


def _unbullet(line: str) -> str:
    return line[len(_BULLET) :].strip() if _is_bullet(line) else line


def _of(sections: list[Section], *kinds: SectionType) -> list[Section]:
    return [s for s in sections if s.section_type in kinds]


def _date_range(line: str) -> tuple[str | None, str | None]:
    match = _DATE_RANGE.search(line)
    return (match.group(1), match.group(2)) if match else (None, None)


def _strip_dates(line: str) -> str:
    return _DATE_RANGE.sub("", line).strip(" |,-–—")


def _skills_from_line(line: str) -> list[str]:
    body = _unbullet(line)
    if ":" in body:
        body = body.split(":", 1)[1]
    names = [part.strip(" .()") for part in _SPLIT_SKILLS.split(body)]
    return [n for n in names if 1 <= len(n) <= 60 and not n.isdigit()]


def extract_resume_heuristically(text: str) -> ResumeExtraction:
    sections = split_sections(text)
    personal = PersonalInfo()
    head = "\n".join(s.content for s in _of(sections, SectionType.CONTACT)) or text[:600]
    if email := _EMAIL.search(head):
        personal.email = email.group(0)
    if phone := _PHONE.search(head):
        personal.phone = phone.group(0).strip()
    personal.links = [m.group(0).rstrip(".,;)") for m in _URL.finditer(head)][:10]
    first_line = next((ln.strip() for ln in head.split("\n") if ln.strip()), "")
    words = first_line.split()
    if 2 <= len(words) <= 5 and all(w.replace(".", "").replace("-", "").isalpha() for w in words):
        personal.full_name = first_line

    result = ResumeExtraction(personal_info=personal)

    for section in _of(sections, SectionType.SKILLS):
        for line in _lines(section):
            for name in _skills_from_line(line):
                result.technical_skills.append(Skill(name=name, evidence=line))

    for section in _of(sections, SectionType.EDUCATION):
        for line in _lines(section):
            degree = _DEGREE.search(line)
            institution = _INSTITUTION.search(line)
            if not (degree or institution):
                continue
            start, end = _date_range(line)
            grade = _GRADE.search(line)
            parts = [p.strip() for p in re.split(r"\s*[|,–—]\s*", _strip_dates(line)) if p.strip()]
            result.education.append(
                EducationEntry(
                    evidence=line,
                    degree=next((p for p in parts if _DEGREE.search(p)), None),
                    institution=next((p for p in parts if _INSTITUTION.search(p)), None),
                    start_date=start,
                    end_date=end,
                    grade=grade.group(1).strip() if grade else None,
                )
            )

    for section in _of(sections, SectionType.EXPERIENCE):
        current: ExperienceEntry | None = None
        for line in _lines(section):
            if _is_bullet(line) and current is not None:
                current.responsibilities.append(
                    Responsibility(description=_unbullet(line), evidence=line)
                )
                continue
            if _is_bullet(line):
                continue
            start, end = _date_range(line)
            head_text = _strip_dates(line)
            pieces = [
                p.strip() for p in re.split(r"\s+(?:at|@)\s+|\s*[|,–—]\s*", head_text) if p.strip()
            ]
            title = pieces[0] if pieces else None
            organization = pieces[1] if len(pieces) > 1 else None
            current = ExperienceEntry(
                evidence=line,
                title=title,
                organization=organization,
                start_date=start,
                end_date=end,
                is_current=bool(end and end.lower() in {"present", "current", "now"}) or None,
            )
            result.experience.append(current)

    for section in _of(sections, SectionType.PROJECTS):
        project: Project | None = None
        for line in _lines(section):
            if _is_bullet(line) and project is not None:
                description = _unbullet(line)
                project.description = (
                    f"{project.description} {description}" if project.description else description
                )
                continue
            if _is_bullet(line):
                continue
            name, _, tech = _strip_dates(line).partition("|")
            project = Project(
                evidence=line,
                name=name.strip() or None,
                technologies=_skills_from_line(tech) if tech else [],
            )
            result.projects.append(project)

    for section in _of(sections, SectionType.CERTIFICATIONS):
        for line in _lines(section):
            result.certifications.append(Certification(name=_unbullet(line), evidence=line))
    for section in _of(sections, SectionType.ACHIEVEMENTS):
        for line in _lines(section):
            result.achievements.append(Achievement(description=_unbullet(line), evidence=line))

    lowered = text.lower()
    for skill in _SOFT_SKILLS:
        position = lowered.find(skill)
        if position < 0:
            continue
        line_start = text.rfind("\n", 0, position) + 1
        line_end = text.find("\n", position)
        line = text[line_start : line_end if line_end >= 0 else len(text)].strip()
        result.soft_skills.append(
            Skill(name=text[position : position + len(skill)], evidence=line, provenance="inferred")
        )
    return result


# --------------------------------------------------------------------------- jobs

_JOB_HEADINGS: dict[str, str] = {
    "requirements": "required_skills",
    "required skills": "required_skills",
    "qualifications": "required_skills",
    "minimum qualifications": "required_skills",
    "basic qualifications": "required_skills",
    "must have": "required_skills",
    "must-have": "required_skills",
    "what you bring": "required_skills",
    "what we're looking for": "required_skills",
    "who you are": "required_skills",
    "skills": "required_skills",
    "requirements and skills": "required_skills",
    "preferred qualifications": "preferred_skills",
    "preferred skills": "preferred_skills",
    "nice to have": "preferred_skills",
    "nice-to-have": "preferred_skills",
    "bonus points": "preferred_skills",
    "good to have": "preferred_skills",
    "bonus": "preferred_skills",
    "pluses": "preferred_skills",
    "responsibilities": "responsibilities",
    "key responsibilities": "responsibilities",
    "what you'll do": "responsibilities",
    "what you will do": "responsibilities",
    "the role": "responsibilities",
    "your role": "responsibilities",
    "duties": "responsibilities",
    "education": "education_requirements",
}
_LEVELS: tuple[tuple[str, ExperienceLevelLiteral], ...] = (
    ("intern", "intern"),
    ("principal", "lead"),
    ("staff", "lead"),
    ("lead", "lead"),
    ("senior", "senior"),
    ("sr.", "senior"),
    ("junior", "entry"),
    ("graduate", "entry"),
    ("entry level", "entry"),
    ("entry-level", "entry"),
    ("mid-level", "mid"),
    ("mid level", "mid"),
)


def _heading_key(line: str) -> str | None:
    key = re.sub(r"[^\w\s'-]", "", line.strip().rstrip(":").lower()).strip()
    key = key.replace("’", "'")
    return _JOB_HEADINGS.get(key) if len(line) <= 60 else None


def extract_job_heuristically(text: str) -> JobExtraction:
    result = JobExtraction()
    lines = [ln.strip() for ln in text.split("\n")]
    non_empty = [ln for ln in lines if ln]
    if non_empty and len(non_empty[0]) <= 100 and _heading_key(non_empty[0]) is None:
        result.title = non_empty[0].removeprefix("Job Title:").strip() or None
    for line in non_empty[:15]:
        match = re.match(r"(?:Company|Organization|Employer)\s*:\s*(.+)", line, re.I)
        if match:
            result.company_name = match.group(1).strip()[:200]
        match = re.match(r"Location\s*:\s*(.+)", line, re.I)
        if match:
            result.location = match.group(1).strip()[:200]
    title_lower = (result.title or "").lower()
    result.experience_level = next((lvl for word, lvl in _LEVELS if word in title_lower), None)

    bucket: str | None = None
    for line in non_empty:
        key = _heading_key(line)
        if key is not None:
            bucket = key
            continue
        if bucket is None or (not _is_bullet(line) and len(line) > 300):
            continue
        body = _unbullet(line)
        if not _is_bullet(line) and bucket != "responsibilities" and len(body.split()) > 40:
            continue
        item = JobRequirementItem(text=body, evidence=line)
        years = _YEARS.search(body)
        if years and bucket in {"required_skills", "preferred_skills"}:
            result.experience_requirements.append(
                JobRequirementItem(text=body, evidence=line, min_years=int(years.group(1)))
            )
            continue
        if bucket == "required_skills" and _DEGREE.search(body):
            result.education_requirements.append(item)
            continue
        getattr(result, bucket).append(item)

    lowered = text.lower()
    for tool in _KNOWN_TOOLS:
        match = re.search(rf"(?<![\w]){re.escape(tool.lower())}(?![\w])", lowered)
        if match:
            start = text.rfind("\n", 0, match.start()) + 1
            end = text.find("\n", match.start())
            line = text[start : end if end >= 0 else len(text)].strip()
            result.tools.append(JobRequirementItem(text=tool, skill=tool, evidence=line))
    for skill in _SOFT_SKILLS:
        position = lowered.find(skill)
        if position >= 0:
            start = text.rfind("\n", 0, position) + 1
            end = text.find("\n", position)
            line = text[start : end if end >= 0 else len(text)].strip()
            result.soft_skills.append(
                JobRequirementItem(text=text[position : position + len(skill)], evidence=line)
            )
    return result


class HeuristicExtractor:
    provider = "fake"
    model_name = HEURISTIC_VERSION

    def versions(self) -> dict[str, str]:
        return {
            "resume_prompt": RESUME_EXTRACTION_PROMPT_VERSION,
            "job_prompt": JOB_EXTRACTION_PROMPT_VERSION,
            "heuristic": HEURISTIC_VERSION,
        }

    async def extract_resume(self, text: str) -> ResumeExtraction:
        return extract_resume_heuristically(text)

    async def extract_job(self, text: str) -> JobExtraction:
        return extract_job_heuristically(text)
