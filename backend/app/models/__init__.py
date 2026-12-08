"""SQLAlchemy models. Importing this package registers every table on Base.metadata."""

from app.models.analysis import Analysis, Recommendation, SkillGap, SkillMatch
from app.models.audit import AuditLog
from app.models.chunk import DocumentChunk
from app.models.interview import InterviewQuestion, InterviewResponse, InterviewSession
from app.models.job import JobDescription, JobRequirement
from app.models.resume import Resume, ResumeSection, ResumeVersion
from app.models.user import EmailVerificationToken, PasswordResetToken, RefreshToken, User

__all__ = [
    "Analysis",
    "AuditLog",
    "DocumentChunk",
    "EmailVerificationToken",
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
    "SkillGap",
    "SkillMatch",
    "User",
]
