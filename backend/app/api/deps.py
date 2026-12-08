"""FastAPI dependency providers.

Shared clients (engine, Redis, ARQ pool) and stateless helpers (password
hasher, token services) are created once per app and read from `app.state`;
per-request objects (DB session, services) are built here. Routers depend on
these providers only, so tests can swap any of them via
`app.dependency_overrides`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.interview.evaluation import AnswerEvaluator
from app.ai.interview.generation import QuestionGenerator
from app.ai.providers import create_answer_evaluator, create_question_generator
from app.ai.rag.retrieval import Retriever
from app.api.cookies import CSRF_HEADER, CookieNames
from app.core.config import Settings
from app.core.errors import ErrorCode, ForbiddenError
from app.core.rate_limit import LocalRateLimitStore, RateLimiter, RateLimitPolicy
from app.core.security import AccessTokenService, CsrfService, PasswordHasher
from app.db.session import session_scope
from app.repositories.users import UserRepository
from app.services.analyses import AnalysisService
from app.services.audit import AuditService, RequestContext
from app.services.auth import AuthContext, AuthService, Credentials
from app.services.dispatch import ProcessingDispatcher
from app.services.email import EmailOutbox, EmailTemplates
from app.services.files import FileLifecycle
from app.services.health import HealthService
from app.services.insights import InsightService
from app.services.interviews import InterviewService
from app.services.jobs import JobService
from app.services.reports import ReportService
from app.services.resumes import ResumeService
from app.services.roadmaps import RoadmapService
from app.services.search import SearchService
from app.services.users import UserService
from app.storage import FileStorage
from app.tasks.queue import TaskQueue

USER_AGENT_MAX = 512


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """One transaction per request: committed if the handler succeeds, else rolled back."""
    async with session_scope(request.app.state.sessionmaker) as session:
        yield session


def get_sessionmaker(request: Request) -> async_sessionmaker[AsyncSession]:
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    return sessionmaker


def get_redis(request: Request) -> Redis:
    redis: Redis = request.app.state.redis
    return redis


def get_task_queue(
    request: Request, settings: Annotated[Settings, Depends(get_app_settings)]
) -> TaskQueue:
    return TaskQueue(request.app.state.arq_redis, settings.queue_name)


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
# scope="function": the transaction is committed (or rolled back) before the
# response is sent, so a failed commit becomes an error response rather than a
# success the client wrongly trusts.
DbSession = Annotated[AsyncSession, Depends(get_db, scope="function")]
SessionmakerDep = Annotated[async_sessionmaker[AsyncSession], Depends(get_sessionmaker)]
RedisDep = Annotated[Redis, Depends(get_redis)]
TaskQueueDep = Annotated[TaskQueue, Depends(get_task_queue)]


def get_health_service(request: Request, settings: SettingsDep, redis: RedisDep) -> HealthService:
    return HealthService(
        engine=request.app.state.engine,
        redis=redis,
        settings=settings,
        expected_db_revision=request.app.state.expected_db_revision,
        storage=request.app.state.storage,
    )


HealthServiceDep = Annotated[HealthService, Depends(get_health_service)]


# --------------------------------------------------------------------------- auth plumbing


def get_request_context(request: Request) -> RequestContext:
    user_agent = request.headers.get("user-agent")
    return RequestContext(
        ip_address=request.client.host if request.client else None,
        user_agent=user_agent[:USER_AGENT_MAX] if user_agent else None,
    )


def get_rate_limiter(request: Request, settings: SettingsDep, redis: RedisDep) -> RateLimiter:
    return RateLimiter(
        redis,
        enabled=settings.rate_limit_enabled,
        failure_mode=settings.rate_limit_redis_failure_mode,
        fallback=request.app.state.rate_limit_fallback,
    )


def get_audit_service(sessionmaker: SessionmakerDep) -> AuditService:
    return AuditService(sessionmaker)


def get_email_outbox(session: DbSession, queue: TaskQueueDep) -> EmailOutbox:
    return EmailOutbox(session, queue)


RequestContextDep = Annotated[RequestContext, Depends(get_request_context)]
RateLimiterDep = Annotated[RateLimiter, Depends(get_rate_limiter)]
AuditServiceDep = Annotated[AuditService, Depends(get_audit_service)]
EmailOutboxDep = Annotated[EmailOutbox, Depends(get_email_outbox)]


def get_auth_service(
    request: Request,
    session: DbSession,
    sessionmaker: SessionmakerDep,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    outbox: EmailOutboxDep,
    audit: AuditServiceDep,
) -> AuthService:
    state = request.app.state
    return AuthService(
        session=session,
        sessionmaker=sessionmaker,
        settings=settings,
        hasher=state.password_hasher,
        access_tokens=state.access_tokens,
        csrf=state.csrf,
        limiter=limiter,
        outbox=outbox,
        audit=audit,
    )


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


async def get_auth_context(
    request: Request, settings: SettingsDep, auth: AuthServiceDep
) -> AuthContext:
    """Authenticate from cookies; state-changing methods also require a valid CSRF token."""
    names = CookieNames(settings)
    return await auth.authenticate(
        Credentials(
            access_token=request.cookies.get(names.access),
            csrf_header=request.headers.get(CSRF_HEADER),
            csrf_cookie=request.cookies.get(names.csrf),
            method=request.method,
        )
    )


AuthContextDep = Annotated[AuthContext, Depends(get_auth_context)]


async def require_verified(auth: AuthContextDep) -> AuthContext:
    if not auth.user.is_verified:
        raise ForbiddenError(
            "Please verify your email address to use this feature.",
            code=ErrorCode.EMAIL_NOT_VERIFIED,
        )
    return auth


VerifiedAuthDep = Annotated[AuthContext, Depends(require_verified)]


def get_storage(request: Request) -> FileStorage:
    storage: FileStorage = request.app.state.storage
    return storage


StorageDep = Annotated[FileStorage, Depends(get_storage)]


def get_file_lifecycle(
    sessionmaker: SessionmakerDep, storage: StorageDep, settings: SettingsDep
) -> FileLifecycle:
    return FileLifecycle(
        sessionmaker=sessionmaker,
        storage=storage,
        orphan_grace=timedelta(minutes=settings.upload_orphan_grace_minutes),
    )


FileLifecycleDep = Annotated[FileLifecycle, Depends(get_file_lifecycle)]


def get_dispatcher(sessionmaker: SessionmakerDep, queue: TaskQueueDep) -> ProcessingDispatcher:
    return ProcessingDispatcher(sessionmaker=sessionmaker, queue=queue)


DispatcherDep = Annotated[ProcessingDispatcher, Depends(get_dispatcher)]


def get_resume_service(
    session: DbSession,
    settings: SettingsDep,
    files: FileLifecycleDep,
    storage: StorageDep,
    dispatcher: DispatcherDep,
    limiter: RateLimiterDep,
    audit: AuditServiceDep,
) -> ResumeService:
    return ResumeService(
        session=session,
        settings=settings,
        files=files,
        storage=storage,
        dispatcher=dispatcher,
        limiter=limiter,
        audit=audit,
    )


def get_job_service(
    session: DbSession,
    settings: SettingsDep,
    files: FileLifecycleDep,
    storage: StorageDep,
    dispatcher: DispatcherDep,
    limiter: RateLimiterDep,
    audit: AuditServiceDep,
) -> JobService:
    return JobService(
        session=session,
        settings=settings,
        files=files,
        storage=storage,
        dispatcher=dispatcher,
        limiter=limiter,
        audit=audit,
    )


ResumeServiceDep = Annotated[ResumeService, Depends(get_resume_service)]
JobServiceDep = Annotated[JobService, Depends(get_job_service)]


def get_retriever(request: Request) -> Retriever:
    retriever: Retriever = request.app.state.retriever
    return retriever


RetrieverDep = Annotated[Retriever, Depends(get_retriever)]


def get_search_service(
    session: DbSession,
    settings: SettingsDep,
    retriever: RetrieverDep,
    limiter: RateLimiterDep,
    dispatcher: DispatcherDep,
) -> SearchService:
    return SearchService(
        session=session,
        settings=settings,
        retriever=retriever,
        limiter=limiter,
        dispatcher=dispatcher,
    )


SearchServiceDep = Annotated[SearchService, Depends(get_search_service)]


def get_analysis_service(
    session: DbSession, settings: SettingsDep, limiter: RateLimiterDep, queue: TaskQueueDep
) -> AnalysisService:
    return AnalysisService(session=session, settings=settings, limiter=limiter, queue=queue)


AnalysisServiceDep = Annotated[AnalysisService, Depends(get_analysis_service)]


def get_insight_service(session: DbSession) -> InsightService:
    return InsightService(session)


InsightServiceDep = Annotated[InsightService, Depends(get_insight_service)]


def get_roadmap_service(
    session: DbSession, settings: SettingsDep, limiter: RateLimiterDep
) -> RoadmapService:
    return RoadmapService(session=session, settings=settings, limiter=limiter)


RoadmapServiceDep = Annotated[RoadmapService, Depends(get_roadmap_service)]


def get_question_generator(request: Request, settings: SettingsDep) -> QuestionGenerator:
    """One generator (and LLM HTTP client) per process; tests override this dependency."""
    generator: QuestionGenerator | None = getattr(request.app.state, "question_generator", None)
    if generator is None:
        generator = create_question_generator(settings)
        request.app.state.question_generator = generator
    return generator


def get_answer_evaluator(request: Request, settings: SettingsDep) -> AnswerEvaluator:
    evaluator: AnswerEvaluator | None = getattr(request.app.state, "answer_evaluator", None)
    if evaluator is None:
        evaluator = create_answer_evaluator(settings)
        request.app.state.answer_evaluator = evaluator
    return evaluator


def get_interview_service(
    session: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    generator: Annotated[QuestionGenerator, Depends(get_question_generator)],
    evaluator: Annotated[AnswerEvaluator, Depends(get_answer_evaluator)],
) -> InterviewService:
    return InterviewService(
        session=session,
        settings=settings,
        limiter=limiter,
        generator=generator,
        evaluator=evaluator,
    )


InterviewServiceDep = Annotated[InterviewService, Depends(get_interview_service)]


def get_user_service(
    request: Request,
    session: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    outbox: EmailOutboxDep,
    audit: AuditServiceDep,
    files: FileLifecycleDep,
) -> UserService:
    hasher: PasswordHasher = request.app.state.password_hasher
    return UserService(
        session=session,
        users=UserRepository(session),
        hasher=hasher,
        limiter=limiter,
        outbox=outbox,
        templates=EmailTemplates(settings),
        audit=audit,
        files=files,
    )


UserServiceDep = Annotated[UserService, Depends(get_user_service)]


def rate_limit_by_ip(policy: RateLimitPolicy) -> Callable[..., Awaitable[None]]:
    """Dependency factory: count the request against `policy` for the client IP."""

    async def dependency(limiter: RateLimiterDep, ctx: RequestContextDep) -> None:
        await limiter.enforce(policy, ctx.ip_address or "unknown")

    return dependency


def build_security_helpers(settings: Settings) -> dict[str, object]:
    """Stateless helpers stored on app.state at startup."""
    return {
        "password_hasher": PasswordHasher(settings),
        "access_tokens": AccessTokenService(settings),
        "csrf": CsrfService(settings),
        # Per-process counters used only while Redis is unreachable.
        "rate_limit_fallback": LocalRateLimitStore(settings.rate_limit_local_max_keys),
    }


def get_report_service(
    session: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    analyses: AnalysisServiceDep,
) -> ReportService:
    return ReportService(session=session, settings=settings, limiter=limiter, analyses=analyses)


ReportServiceDep = Annotated[ReportService, Depends(get_report_service)]
