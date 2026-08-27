"""Stable application contracts for persisted diagnosis runs."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from diagnosis.dashboard.models import DashboardSnapshot
from diagnosis.mvp.models import DiagnosticMVPReport
from diagnosis.rewriting.models import RewriteReport


class RunStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    DEAD_LETTER = "dead_letter"


class AttemptStatus(str, Enum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    EXPIRED = "expired"
    ABANDONED = "abandoned"


DEFAULT_MAX_RECOVERY_ATTEMPTS = 2


class ApplicationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    @field_validator("*", mode="after")
    @classmethod
    def datetimes_are_aware(cls, value: Any) -> Any:
        if isinstance(value, datetime) and value.tzinfo is None:
            raise ValueError("datetimes must be timezone-aware")
        return value


class AnalysisRunRecord(ApplicationModel):
    """Persisted run metadata and JSON artifacts.

    Payload dictionaries deliberately keep the storage boundary independent of
    future domain-schema migrations. The service validates them back into the
    versioned domain models before returning an artifact bundle.
    """

    run_id: str = Field(min_length=1)
    status: RunStatus
    version: int = Field(ge=1)
    request_checksum: str = Field(min_length=64, max_length=64)
    source_document_checksum: str = Field(min_length=64, max_length=64)
    request_payload: dict[str, Any]
    diagnosis_payload: dict[str, Any] | None = None
    rewrite_payload: dict[str, Any] | None = None
    dashboard_payload: dict[str, Any] | None = None
    error: str | None = None
    current_attempt_id: str | None = None
    current_worker_id: str | None = None
    lease_expires_at: datetime | None = None
    recovery_count: int = Field(default=0, ge=0)
    max_recovery_attempts: int = Field(default=DEFAULT_MAX_RECOVERY_ATTEMPTS, ge=0)
    terminal_reason: str | None = None
    external_api_calls: int = Field(default=0, ge=0)
    product_total_score: None = None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def terminal_state_is_consistent(self) -> "AnalysisRunRecord":
        artifacts = (
            self.diagnosis_payload,
            self.rewrite_payload,
            self.dashboard_payload,
        )
        if self.status == RunStatus.COMPLETED:
            if any(item is None for item in artifacts):
                raise ValueError("completed runs require diagnosis, rewrite, and dashboard artifacts")
        elif any(item is not None for item in artifacts):
            raise ValueError("only completed runs may contain final artifacts")
        terminal_failures = {RunStatus.FAILED, RunStatus.DEAD_LETTER}
        if self.status in terminal_failures and (not self.error or not self.terminal_reason):
            raise ValueError("failed and dead-letter runs require error and terminal_reason")
        if self.status not in terminal_failures and (
            self.error is not None or self.terminal_reason is not None
        ):
            raise ValueError("only failed and dead-letter runs may contain terminal errors")
        if self.status == RunStatus.RUNNING:
            if not self.current_attempt_id or not self.current_worker_id or self.lease_expires_at is None:
                raise ValueError("running runs require an active attempt, worker, and lease")
        elif self.current_worker_id is not None or self.lease_expires_at is not None:
            raise ValueError("only running runs may contain an active worker or lease")
        return self


class AnalysisRunSummary(ApplicationModel):
    run_id: str
    status: RunStatus
    version: int
    request_checksum: str
    source_document_checksum: str
    current_attempt_id: str | None
    current_worker_id: str | None
    lease_expires_at: datetime | None
    recovery_count: int
    max_recovery_attempts: int
    terminal_reason: str | None
    external_api_calls: int
    product_total_score: None = None
    error: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_record(cls, record: AnalysisRunRecord) -> "AnalysisRunSummary":
        return cls(**record.model_dump(exclude={
            "request_payload",
            "diagnosis_payload",
            "rewrite_payload",
            "dashboard_payload",
        }))


class AnalysisArtifacts(ApplicationModel):
    run: AnalysisRunSummary
    diagnosis: DiagnosticMVPReport
    rewrite: RewriteReport
    dashboard: DashboardSnapshot


class AnalysisAttemptRecord(ApplicationModel):
    attempt_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    attempt_number: int = Field(ge=1)
    worker_id: str = Field(min_length=1)
    fencing_token: int = Field(ge=1)
    status: AttemptStatus
    claimed_at: datetime
    lease_expires_at: datetime
    last_heartbeat_at: datetime
    finished_at: datetime | None = None
    outcome: str | None = None
    error_class: str | None = None
    error_message: str | None = None
    previous_attempt_id: str | None = None
    provenance: str = Field(min_length=1)

    @model_validator(mode="after")
    def attempt_state_is_consistent(self) -> "AnalysisAttemptRecord":
        if self.lease_expires_at <= self.claimed_at:
            raise ValueError("attempt lease must end after claimed_at")
        if self.last_heartbeat_at < self.claimed_at:
            raise ValueError("last heartbeat cannot precede claim")
        if self.status == AttemptStatus.RUNNING:
            if self.finished_at is not None or self.outcome is not None:
                raise ValueError("running attempts cannot have a terminal outcome")
        elif self.finished_at is None or not self.outcome:
            raise ValueError("terminal attempts require finished_at and outcome")
        if self.status == AttemptStatus.FAILED and (
            not self.error_class or not self.error_message
        ):
            raise ValueError("failed attempts require error details")
        return self


class WorkerClaim(ApplicationModel):
    disposition: Literal["claimed", "recovered", "dead_letter"]
    run: AnalysisRunRecord
    attempt: AnalysisAttemptRecord


class RunAuditEvent(ApplicationModel):
    event_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    event_type: str = Field(min_length=1)
    actor_id: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    provenance: str = Field(min_length=1)
    from_status: RunStatus
    to_status: RunStatus
    run_version: int = Field(ge=1)
    created_at: datetime
