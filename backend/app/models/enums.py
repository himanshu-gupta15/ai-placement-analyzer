"""Enumerations persisted in the database (stored as VARCHAR + CHECK)."""

from enum import StrEnum


class ThemePreference(StrEnum):
    SYSTEM = "system"
    LIGHT = "light"
    DARK = "dark"


class ExtractionStatus(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    OCR_REQUIRED = "ocr_required"


class SectionType(StrEnum):
    CONTACT = "contact"
    SUMMARY = "summary"
    EDUCATION = "education"
    EXPERIENCE = "experience"
    PROJECTS = "projects"
    SKILLS = "skills"
    CERTIFICATIONS = "certifications"
    ACHIEVEMENTS = "achievements"
    OTHER = "other"


class ExperienceLevel(StrEnum):
    INTERN = "intern"
    ENTRY = "entry"
    MID = "mid"
    SENIOR = "senior"
    LEAD = "lead"
    UNSPECIFIED = "unspecified"


class JobSource(StrEnum):
    PASTE = "paste"
    FILE = "file"


class RequirementCategory(StrEnum):
    REQUIRED_SKILL = "required_skill"
    PREFERRED_SKILL = "preferred_skill"
    SOFT_SKILL = "soft_skill"
    EXPERIENCE = "experience"
    EDUCATION = "education"
    RESPONSIBILITY = "responsibility"
    TOOL = "tool"


class RequirementSource(StrEnum):
    EXTRACTED = "extracted"
    USER_ADDED = "user_added"
    USER_EDITED = "user_edited"


class AnalysisStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


ACTIVE_ANALYSIS_STATUSES = (AnalysisStatus.PENDING, AnalysisStatus.PROCESSING)


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class RequirementType(StrEnum):
    REQUIRED = "required"
    PREFERRED = "preferred"
    SOFT = "soft"


class MatchStatus(StrEnum):
    MATCHED = "matched"
    PARTIAL = "partial"
    MISSING = "missing"
    UNVERIFIABLE = "unverifiable"


class MatchMethod(StrEnum):
    EXACT = "exact"
    ALIAS = "alias"
    FAMILY = "family"
    SEMANTIC = "semantic"
    NONE = "none"


class GapType(StrEnum):
    MISSING_REQUIRED = "missing_required"
    MISSING_PREFERRED = "missing_preferred"
    NEEDS_EVIDENCE = "needs_evidence"
    PARTIAL = "partial"


class Priority(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class RecommendationCategory(StrEnum):
    SKILLS = "skills"
    EXPERIENCE = "experience"
    PROJECTS = "projects"
    FORMATTING = "formatting"
    ATS = "ats"
    EDUCATION = "education"


class QuestionCategory(StrEnum):
    TECHNICAL = "technical"
    DSA = "dsa"
    LANGUAGE = "language"
    FRAMEWORK = "framework"
    DATABASE = "database"
    SYSTEM_DESIGN = "system_design"
    PROJECT = "project"
    HR = "hr"
    BEHAVIORAL = "behavioral"


class Difficulty(StrEnum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class InterviewMode(StrEnum):
    TECHNICAL = "technical"
    HR = "hr"
    MIXED = "mixed"


class SessionStatus(StrEnum):
    ACTIVE = "active"
    COMPLETED = "completed"
    ABANDONED = "abandoned"


class DocumentType(StrEnum):
    RESUME = "resume"
    JOB_DESCRIPTION = "job_description"
