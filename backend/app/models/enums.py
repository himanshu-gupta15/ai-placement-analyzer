"""Enumerations persisted in the database (stored as VARCHAR + CHECK)."""

from enum import StrEnum


class ThemePreference(StrEnum):
    SYSTEM = "system"
    LIGHT = "light"
    DARK = "dark"


class ProcessingStatus(StrEnum):
    """Lifecycle of an uploaded document.

    uploaded   -> stored and committed; not yet handed to the queue
    pending    -> queued for the worker
    processing -> claimed by a worker (holds a lease)
    completed  -> text and structured data extracted
    failed     -> see error_code / error_message / retryable
    """

    UPLOADED = "uploaded"
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


# Statuses the recovery sweeper looks at.
UNFINISHED_PROCESSING_STATUSES = (
    ProcessingStatus.UPLOADED,
    ProcessingStatus.PENDING,
    ProcessingStatus.PROCESSING,
)


class ProcessingStage(StrEnum):
    QUEUED = "queued"
    EXTRACTING_TEXT = "extracting_text"
    ANALYZING = "analyzing"
    DONE = "done"


class EmbeddingStatus(StrEnum):
    """Indexing of a processed document's chunks for retrieval (separate from processing)."""

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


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


class Provenance(StrEnum):
    EXPLICIT = "explicit"
    INFERRED = "inferred"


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
    DSA = "dsa"
    CPP = "cpp"
    JAVA = "java"
    PYTHON = "python"
    JAVASCRIPT = "javascript"
    REACT = "react"
    NEXTJS = "nextjs"
    NODEJS = "nodejs"
    FASTAPI = "fastapi"
    SQL = "sql"
    DBMS = "dbms"
    OPERATING_SYSTEMS = "operating_systems"
    COMPUTER_NETWORKS = "computer_networks"
    SYSTEM_DESIGN = "system_design"
    AI_ML = "ai_ml"
    RAG_LLM = "rag_llm"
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


class ResponseKind(StrEnum):
    QUESTION = "question"
    FOLLOW_UP = "follow_up"


class ResponseStatus(StrEnum):
    PENDING = "pending"  # asked, not answered yet
    EVALUATED = "evaluated"
    EVALUATION_FAILED = "evaluation_failed"  # answer stored; evaluation can be retried
    SKIPPED = "skipped"  # never scored


class MilestoneLevel(StrEnum):
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"


class MilestoneStatus(StrEnum):
    OPEN = "open"
    COMPLETED = "completed"


class GenerationSource(StrEnum):
    LLM = "llm"
    TEMPLATE = "template"  # offline, deterministic (fake provider or LLM fallback)
    USER = "user"
