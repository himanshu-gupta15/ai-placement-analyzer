"""SQLAlchemy models. Importing this package registers every table on Base.metadata."""

from app.models.analysis import Analysis, Recommendation, SkillGap, SkillMatch
from app.models.audit import AuditLog
from app.models.chunk import DocumentChunk
from app.models.interview import InterviewQuestion, InterviewResponse, InterviewSession
from app.models.job import JobDescription, JobRequirement
from app.models.processing import DocumentProcessingError, FileDeletion, StoredFile
from app.models.resume import Resume, ResumeSection, ResumeVersion
from app.models.roadmap import Roadmap, RoadmapMilestone
from app.models.user import EmailVerificationToken, PasswordResetToken, RefreshToken, User

__all__ = [
    "Analysis",
    "AuditLog",
    "DocumentChunk",
    "DocumentProcessingError",
    "EmailVerificationToken",
    "FileDeletion",
    "InterviewQuestion",
    "InterviewResponse",
    "InterviewSession",
    "JobDescription",
    "JobRequirement",
    "PasswordResetToken",
    "Recommendation",
    "RefreshToken",
    "Resume",
    "ResumeSection",
    "ResumeVersion",
    "Roadmap",
    "RoadmapMilestone",
    "SkillGap",
    "SkillMatch",
    "StoredFile",
    "User",
]
