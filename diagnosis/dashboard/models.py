"""Stable read models for the Phase 4 diagnosis and evaluation dashboard."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from diagnosis.evaluation.models import EvaluationReport
from diagnosis.rewriting.models import FeedbackEntry
from diagnosis.schemas import (
    ConfidenceLevel,
    DisagreementStatus,
    Provenance,
    ViewerState,
)


class StringEnum(str, Enum):
    """JSON-friendly enum base."""


class RegressionStatus(StringEnum):
    QUEUED = "queued"
    ACTIVE = "active"
    RESOLVED = "resolved"


class DashboardModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class ViewerStatePoint(DashboardModel):
    beat_id: str = Field(min_length=1)
    order: int = Field(ge=0)
    summary: str | None
    timing_range_sec: tuple[float, float] | None
    timing_confidence: ConfidenceLevel | None
    changed_dimensions: list[str] = Field(min_length=1)
    entry_state: ViewerState
    exit_state: ViewerState


class IssueCard(DashboardModel):
    issue_id: str = Field(min_length=1)
    rule_id: str = Field(min_length=1)
    status: DisagreementStatus
    requires_human_confirmation: bool
    confidence: ConfidenceLevel
    evidence_segment_ids: list[str]
    evidence_beat_ids: list[str]
    timing_range_sec: tuple[float, float] | None
    risk_label: str = Field(min_length=1)
    risk_hypothesis: str = Field(min_length=1)
    alternative_explanations: list[str]


class ModelEvaluationRun(DashboardModel):
    model_version: str = Field(min_length=1)
    fixture_version: str = Field(min_length=1)
    split: str = Field(pattern="^(development|blind)$")
    frozen: bool
    report: EvaluationReport


class EvaluationCard(DashboardModel):
    model_version: str = Field(min_length=1)
    fixture_version: str = Field(min_length=1)
    split: str
    frozen: bool
    case_count: int = Field(ge=0)
    metrics: dict[str, float | None]
    invalid_evidence_references: list[str]
    maturity: str = Field(pattern="^experimental$")
    external_api_calls: int = Field(ge=0)


class FeedbackPanel(DashboardModel):
    total_events: int = Field(ge=0)
    latest_accepted: int = Field(ge=0)
    latest_rejected: int = Field(ge=0)
    latest_by_candidate: dict[str, FeedbackEntry]


class RegressionSampleRevision(DashboardModel):
    id: str = Field(min_length=1)
    sample_key: str = Field(min_length=1)
    source_document_checksum: str = Field(min_length=64, max_length=64)
    candidate_id: str = Field(min_length=1)
    feedback_id: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    trigger_issue_ids: list[str] = Field(min_length=1)
    status: RegressionStatus
    actor_id: str = Field(min_length=1)
    revision: int = Field(ge=1)
    previous_revision_id: str | None = None
    provenance: Provenance


class DashboardSnapshot(DashboardModel):
    phase: str = "phase4"
    source_document_checksum: str = Field(min_length=64, max_length=64)
    viewer_state_timeline: list[ViewerStatePoint]
    issue_cards: list[IssueCard]
    evaluation_cards: list[EvaluationCard]
    feedback: FeedbackPanel
    regression_samples: list[RegressionSampleRevision]
    candidate_count: int = Field(ge=0)
    eligible_candidate_count: int = Field(ge=0)
    warnings: list[str]
    product_total_score: None = None
    external_api_calls: int = Field(default=0, ge=0)
    provenance: Provenance

    @model_validator(mode="after")
    def no_hidden_external_calls_or_fake_score(self) -> "DashboardSnapshot":
        observed = sum(card.external_api_calls for card in self.evaluation_cards)
        if self.external_api_calls != observed:
            raise ValueError("dashboard external call count must equal its evaluation inputs")
        return self
