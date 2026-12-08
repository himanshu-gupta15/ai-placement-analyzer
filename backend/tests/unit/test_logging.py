from __future__ import annotations

import json
import logging

import pytest
import structlog

from app.core.logging import REDACTED, configure_logging, get_logger, redact_sensitive


def test_sensitive_keys_are_redacted() -> None:
    event = redact_sensitive(
        None,
        "info",
        {
            "event": "login",
            "password": "hunter2",
            "api_key": "sk-123",
            "Authorization": "Bearer abc",
            "refresh_token": "rt",
            "email_count": 3,
        },
    )
    assert event["password"] == REDACTED
    assert event["api_key"] == REDACTED
    assert event["Authorization"] == REDACTED
    assert event["refresh_token"] == REDACTED
    assert event["email_count"] == 3


def test_nested_values_and_url_credentials_are_redacted() -> None:
    event = redact_sensitive(
        None,
        "info",
        {
            "event": "connect postgresql+asyncpg://apa:s3cret@db:5432/x failed",
            "context": {"secret": "x", "items": [{"token": "y"}], "host": "db"},
            "url": "redis://default:pw@redis:6379/0",
        },
    )
    assert "s3cret" not in event["event"]
    assert event["context"]["secret"] == REDACTED
    assert event["context"]["items"][0]["token"] == REDACTED
    assert event["context"]["host"] == "db"
    assert "pw@" not in event["url"]


def test_json_logs_include_request_context_and_redact(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO", json_logs=True)
    structlog.contextvars.bind_contextvars(request_id="req-12345678")
    try:
        get_logger("test").info("user_event", password="hunter2", action="x")
    finally:
        structlog.contextvars.clear_contextvars()
        configure_logging("WARNING", json_logs=False)
    line = capsys.readouterr().err.strip().splitlines()[-1]
    record = json.loads(line)
    assert record["event"] == "user_event"
    assert record["request_id"] == "req-12345678"
    assert record["password"] == REDACTED
    assert record["level"] == "info"


def test_stdlib_loggers_are_routed_through_structlog(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json_logs=True)
    try:
        logging.getLogger("uvicorn.error").warning("dsn is postgresql://u:pw@h/db")
    finally:
        configure_logging("WARNING", json_logs=False)
    record = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert "pw@" not in record["event"]
