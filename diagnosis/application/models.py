"""Stable application contracts for persisted diagnosis runs."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from diagnosis.dashboard.models import DashboardSnapshot
from diagnosis.mvp.models import DiagnosticMVPReport
from diagnosis.rewriting.models import RewriteReport


class RunStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class ApplicationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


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
        if self.status == RunStatus.COMPLETED and any(item is None for item in artifacts):
            raise ValueError("completed runs require diagnosis, rewrite, and dashboard artifacts")
        if self.status == RunStatus.FAILED and not self.error:
            raise ValueError("failed runs require an error message")
        if self.status != RunStatus.FAILED and self.error is not None:
            raise ValueError("only failed runs may contain an error message")
        return self


class AnalysisRunSummary(ApplicationModel):
    run_id: str
    status: RunStatus
    version: int
    request_checksum: str
    source_document_checksum: str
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
