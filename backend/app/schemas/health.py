from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel


class OverallStatus(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


class ComponentState(StrEnum):
    OK = "ok"
    ERROR = "error"
    MISSING = "missing"
    OUTDATED = "outdated"
    UNKNOWN = "unknown"


class ComponentStatus(BaseModel):
    status: ComponentState
    # A short, safe reason code. Never contains connection strings or raw errors.
    detail: str | None = None
    required: bool


class LivenessResponse(BaseModel):
    status: OverallStatus = OverallStatus.OK


class ReadinessResponse(BaseModel):
    status: OverallStatus
    components: dict[str, ComponentStatus]
