"""Error model and global exception handlers.

Every error response has the same shape:

    {"error": {"code": "...", "message": "...", "details": {...}, "request_id": "..."}}

`code` is a stable machine-readable value shared with the frontend. Messages are
safe for end users; technical details (stack traces, SQL, provider errors) are
logged, never returned.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, IntegrityError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core import metrics
from app.core.logging import get_logger

logger = get_logger(__name__)


class ErrorCode(StrEnum):
    # Generic
    INTERNAL_ERROR = "INTERNAL_ERROR"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    BAD_REQUEST = "BAD_REQUEST"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    CONFLICT = "CONFLICT"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    RATE_LIMITED = "RATE_LIMITED"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    # Infrastructure
    DATABASE_UNAVAILABLE = "DATABASE_UNAVAILABLE"
    QUEUE_UNAVAILABLE = "QUEUE_UNAVAILABLE"
    STORAGE_UNAVAILABLE = "STORAGE_UNAVAILABLE"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    # Idempotency
    IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
    # Authentication
    NOT_AUTHENTICATED = "NOT_AUTHENTICATED"
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    ACCESS_TOKEN_EXPIRED = "ACCESS_TOKEN_EXPIRED"  # client should call /auth/refresh
    INVALID_TOKEN = "INVALID_TOKEN"
    SESSION_EXPIRED = "SESSION_EXPIRED"  # client must log in again
    SESSION_REVOKED = "SESSION_REVOKED"
    REFRESH_TOKEN_REUSED = "REFRESH_TOKEN_REUSED"
    TOKEN_ROTATED = "TOKEN_ROTATED"  # concurrent refresh; retry the original request
    CSRF_FAILED = "CSRF_FAILED"
    WEAK_PASSWORD = "WEAK_PASSWORD"
    INVALID_CURRENT_PASSWORD = "INVALID_CURRENT_PASSWORD"
    INVALID_OR_EXPIRED_TOKEN = "INVALID_OR_EXPIRED_TOKEN"
    EMAIL_NOT_VERIFIED = "EMAIL_NOT_VERIFIED"
    # Uploads (rejected synchronously, nothing is stored)
    EMPTY_FILE = "EMPTY_FILE"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    UNSUPPORTED_FILE_TYPE = "UNSUPPORTED_FILE_TYPE"
    FILE_TYPE_MISMATCH = "FILE_TYPE_MISMATCH"
    DUPLICATE_DOCUMENT = "DUPLICATE_DOCUMENT"
    # Document processing (stored on the document; also returned by the API)
    DOCUMENT_ENCRYPTED = "DOCUMENT_ENCRYPTED"
    DOCUMENT_CORRUPTED = "DOCUMENT_CORRUPTED"
    DOCUMENT_TOO_LONG = "DOCUMENT_TOO_LONG"
    OCR_REQUIRED = "OCR_REQUIRED"
    NO_TEXT_FOUND = "NO_TEXT_FOUND"
    AI_EXTRACTION_FAILED = "AI_EXTRACTION_FAILED"
    PROCESSING_FAILED = "PROCESSING_FAILED"
    FILE_MISSING = "FILE_MISSING"
    # Document lifecycle
    DOCUMENT_NOT_RETRYABLE = "DOCUMENT_NOT_RETRYABLE"
    DOCUMENT_NOT_READY = "DOCUMENT_NOT_READY"
    DOCUMENT_IN_USE = "DOCUMENT_IN_USE"
    # Analyses
    ANALYSIS_IN_PROGRESS = "ANALYSIS_IN_PROGRESS"
    ANALYSIS_NOT_RETRYABLE = "ANALYSIS_NOT_RETRYABLE"
    # Roadmaps and interviews
    DUPLICATE_MILESTONE = "DUPLICATE_MILESTONE"
    NO_QUESTIONS_AVAILABLE = "NO_QUESTIONS_AVAILABLE"
    SESSION_NOT_ACTIVE = "SESSION_NOT_ACTIVE"
    NOT_CURRENT_QUESTION = "NOT_CURRENT_QUESTION"
    ANSWER_ALREADY_SUBMITTED = "ANSWER_ALREADY_SUBMITTED"
    EVALUATION_NOT_RETRYABLE = "EVALUATION_NOT_RETRYABLE"
    AI_UNAVAILABLE = "AI_UNAVAILABLE"
    REPORT_FAILED = "REPORT_FAILED"


class AppError(Exception):
    """Base class for errors that map to a safe API response."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    code: ErrorCode = ErrorCode.INTERNAL_ERROR
    message: str = "An unexpected error occurred. Please try again."

    def __init__(
        self,
        message: str | None = None,
        *,
        code: ErrorCode | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.message = message or self.message
        self.code = code or self.code
        self.status_code = status_code or self.status_code
        self.details = details or {}
        self.headers = headers or {}
        super().__init__(self.message)


class NotFoundError(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = ErrorCode.NOT_FOUND
    message = "The requested resource was not found."


class ConflictError(AppError):
    status_code = status.HTTP_409_CONFLICT
    code = ErrorCode.CONFLICT
    message = "The request conflicts with the current state of the resource."


class BadRequestError(AppError):
    status_code = status.HTTP_400_BAD_REQUEST
    code = ErrorCode.BAD_REQUEST
    message = "The request could not be processed."


class ServiceUnavailableError(AppError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = ErrorCode.SERVICE_UNAVAILABLE
    message = "The service is temporarily unavailable. Please try again shortly."


class DatabaseUnavailableError(ServiceUnavailableError):
    code = ErrorCode.DATABASE_UNAVAILABLE
    message = "The database is temporarily unavailable. Please try again shortly."


class AuthenticationError(AppError):
    status_code = status.HTTP_401_UNAUTHORIZED
    code = ErrorCode.NOT_AUTHENTICATED
    message = "Please log in to continue."


class SessionTerminatedError(AuthenticationError):
    """The login session can no longer be used; the client's auth cookies are cleared."""

    code = ErrorCode.SESSION_EXPIRED
    message = "Your session has ended. Please log in again."


class ForbiddenError(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = ErrorCode.FORBIDDEN
    message = "You do not have permission to perform this action."


class RateLimitedError(AppError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    code = ErrorCode.RATE_LIMITED
    message = "Too many attempts. Please wait a moment and try again."

    def __init__(self, retry_after_s: int, message: str | None = None) -> None:
        super().__init__(
            message,
            details={"retry_after_seconds": retry_after_s},
            headers={"Retry-After": str(retry_after_s)},
        )


class QueueUnavailableError(ServiceUnavailableError):
    code = ErrorCode.QUEUE_UNAVAILABLE
    message = "Background processing is temporarily unavailable. Please try again shortly."


_HTTP_STATUS_CODES: dict[int, ErrorCode] = {
    400: ErrorCode.BAD_REQUEST,
    401: ErrorCode.UNAUTHORIZED,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    409: ErrorCode.CONFLICT,
    413: ErrorCode.PAYLOAD_TOO_LARGE,
    422: ErrorCode.VALIDATION_ERROR,
    429: ErrorCode.RATE_LIMITED,
    503: ErrorCode.SERVICE_UNAVAILABLE,
}

_HTTP_MESSAGES: dict[int, str] = {
    401: "Authentication is required.",
    403: "You do not have permission to perform this action.",
    404: "The requested resource was not found.",
    405: "This method is not allowed for this endpoint.",
    429: "Too many requests. Please slow down and try again.",
}


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def error_response(
    request: Request,
    *,
    status_code: int,
    code: ErrorCode | str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    request_id = _request_id(request)
    body = {
        "error": {
            "code": str(code),
            "message": message,
            "details": details or {},
            "request_id": request_id,
        }
    }
    response_headers = dict(headers or {})
    if request_id:
        response_headers["X-Request-ID"] = request_id
    return JSONResponse(status_code=status_code, content=body, headers=response_headers)


async def _app_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    log = logger.warning if exc.status_code < 500 else logger.error
    log("app_error", code=str(exc.code), status=exc.status_code)
    headers = dict(exc.headers)
    if exc.status_code == 503:
        headers.setdefault("Retry-After", "5")
    return error_response(
        request,
        status_code=exc.status_code,
        code=exc.code,
        message=exc.message,
        details=exc.details,
        headers=headers,
    )


async def _validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    # Never echo submitted values back: they may contain passwords or document text.
    fields = [
        {
            "loc": [str(part) for part in err.get("loc", ())],
            "message": err.get("msg", "Invalid value"),
            "type": err.get("type", "value_error"),
        }
        for err in exc.errors()
    ]
    return error_response(
        request,
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code=ErrorCode.VALIDATION_ERROR,
        message="Some fields are missing or invalid.",
        details={"fields": fields},
    )


async def _http_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = _HTTP_STATUS_CODES.get(exc.status_code, ErrorCode.BAD_REQUEST)
    if exc.status_code >= 500:
        code = ErrorCode.INTERNAL_ERROR
    message = _HTTP_MESSAGES.get(exc.status_code)
    if message is None:
        message = (
            exc.detail
            if isinstance(exc.detail, str) and exc.status_code < 500
            else (AppError.message)
        )
    return error_response(
        request,
        status_code=exc.status_code,
        code=code,
        message=message,
        headers=getattr(exc, "headers", None),
    )


async def _integrity_error_handler(request: Request, exc: Exception) -> JSONResponse:
    # Services translate expected constraint violations into specific errors;
    # anything reaching here is unexpected but still not the client's fault to see.
    constraint = getattr(getattr(exc, "orig", None), "constraint_name", None)
    logger.warning("integrity_error", constraint=constraint)
    return error_response(
        request,
        status_code=status.HTTP_409_CONFLICT,
        code=ErrorCode.CONFLICT,
        message=ConflictError.message,
    )


async def _database_unavailable_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error("database_unavailable", error_type=type(exc).__name__)
    return error_response(
        request,
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        code=ErrorCode.DATABASE_UNAVAILABLE,
        message="The database is temporarily unavailable. Please try again shortly.",
        headers={"Retry-After": "5"},
    )


async def _dbapi_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DBAPIError)
    if exc.connection_invalidated:
        return await _database_unavailable_handler(request, exc)
    return await _unhandled_error_handler(request, exc)


async def _unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    metrics.UNHANDLED_ERRORS.inc()
    logger.exception("unhandled_error", error_type=type(exc).__name__)
    return error_response(
        request,
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        code=ErrorCode.INTERNAL_ERROR,
        message=AppError.message,
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_error_handler)
    app.add_exception_handler(IntegrityError, _integrity_error_handler)
    app.add_exception_handler(OperationalError, _database_unavailable_handler)
    app.add_exception_handler(InterfaceError, _database_unavailable_handler)
    app.add_exception_handler(PoolTimeoutError, _database_unavailable_handler)
    app.add_exception_handler(DBAPIError, _dbapi_error_handler)
    app.add_exception_handler(Exception, _unhandled_error_handler)
