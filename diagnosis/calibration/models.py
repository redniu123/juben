"""Strict Phase 5B contracts for authorized offline outcome calibration."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime
from enum import Enum
from pathlib import PurePath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StringEnum(str, Enum):
    """JSON-friendly enum base."""


class DatasetKind(StringEnum):
    SYNTHETIC_CONTRACT_FIXTURE = "synthetic_contract_fixture"
    AUTHORIZED_REAL_OUTCOMES = "authorized_real_outcomes"


class AnonymizationStatus(StringEnum):
    APPLIED = "applied"
    NOT_REQUIRED = "not_required"


class MetricKind(StringEnum):
    RATE = "rate"
    MEAN = "mean"
    COUNT = "count"


class MetricDirection(StringEnum):
    HIGHER_IS_BETTER = "higher_is_better"
    LOWER_IS_BETTER = "lower_is_better"
    GUARDRAIL_ONLY = "guardrail_only"


class ObservationRole(StringEnum):
    BASELINE = "baseline"
    CANDIDATE = "candidate"
    ORDINARY_CONTROL = "ordinary_control"
    FAILURE_CONTROL = "failure_control"


class StudyDesign(StringEnum):
    RANDOMIZED_AB = "randomized_ab"
    MATCHED_VERSION = "matched_version"
    OBSERVATIONAL = "observational"


class MatchingDimension(StringEnum):
    ANONYMOUS_ACCOUNT_ID = "anonymous_account_id"
    CONTENT_TYPE = "content_type"
    GENRE = "genre"
    DURATION = "duration"
    TRAFFIC_SOURCE = "traffic_source"
    PAID_TRAFFIC = "paid_traffic"


class HumanReviewStatus(StringEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class CalibrationStatus(StringEnum):
    CONTRACT_VALIDATION_ONLY = "contract_validation_only"
    BLOCKED = "blocked"
    DESCRIPTIVE_ONLY = "descriptive_only"
    HUMAN_REVIEW_READY = "human_review_ready"


class ComparabilityStatus(StringEnum):
    COMPARABLE = "comparable"
    LIMITED = "limited"
    BLOCKED = "blocked"


class InferenceLevel(StringEnum):
    DESCRIPTIVE_ONLY = "descriptive_only"
    CONTROLLED_ASSOCIATION = "controlled_association"


class MetricInterpretation(StringEnum):
    IMPROVED = "improved"
    WORSENED = "worsened"
    UNCHANGED = "unchanged"
    GUARDRAIL_REVIEW = "guardrail_review"
    NOT_INTERPRETABLE = "not_interpretable"


class CalibrationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


def _require_timezone(value: datetime, label: str) -> datetime:
    if value.utcoffset() is None:
        raise ValueError(f"{label} must include a timezone")
    return value


class DataUseAuthorization(CalibrationModel):
    authorization_reference: str = Field(min_length=1)
    authorized_purposes: list[
        Literal["offline_calibration", "internal_trial_report"]
    ] = Field(min_length=2, max_length=2)
    granted_at: datetime
    use_authorized: Literal[True] = True
    external_network_allowed: Literal[False] = False
    external_upload_allowed: Literal[False] = False
    public_redistribution_allowed: Literal[False] = False

    @field_validator("granted_at")
    @classmethod
    def granted_at_has_timezone(cls, value: datetime) -> datetime:
        return _require_timezone(value, "authorization granted_at")

    @model_validator(mode="after")
    def purposes_are_exact(self) -> "DataUseAuthorization":
        expected = {"offline_calibration", "internal_trial_report"}
        if set(self.authorized_purposes) != expected:
            raise ValueError("authorization must cover offline calibration and internal trial reporting")
        return self


class AnonymizationReview(CalibrationModel):
    status: AnonymizationStatus
    direct_identifiers_removed: Literal[True] = True
    pseudonymous_ids_used: Literal[True] = True
    notes: str = Field(min_length=1)


class TrialMetricDefinition(CalibrationModel):
    metric_id: str = Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")
    name: str = Field(min_length=1)
    kind: MetricKind
    unit: str = Field(min_length=1)
    direction: MetricDirection
    operational_definition: str = Field(min_length=1)
    numerator_definition: str | None = None
    denominator_definition: str | None = None
    observation_window: str = Field(min_length=1)
    invalidation_conditions: list[str] = Field(min_length=1)
    confounders: list[str] = Field(min_length=1)
    forbidden_inferences: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def rate_has_fraction_definition(self) -> "TrialMetricDefinition":
        if self.kind == MetricKind.RATE and (
            not self.numerator_definition or not self.denominator_definition
        ):
            raise ValueError("rate metrics require numerator and denominator definitions")
        if bool(self.numerator_definition) != bool(self.denominator_definition):
            raise ValueError("numerator and denominator definitions must be supplied together")
        return self


class TrialMetricValue(CalibrationModel):
    metric_id: str = Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")
    value: float = Field(ge=0, allow_inf_nan=False)
    sample_size: int = Field(gt=0)
    numerator: int | None = Field(default=None, ge=0)
    denominator: int | None = Field(default=None, gt=0)
    source_artifact_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,95}$")
    source_row: int = Field(ge=2)

    @model_validator(mode="after")
    def fraction_is_complete(self) -> "TrialMetricValue":
        if (self.numerator is None) != (self.denominator is None):
            raise ValueError("numerator and denominator must be supplied together")
        if self.numerator is not None and self.denominator is not None:
            if self.numerator > self.denominator:
                raise ValueError("numerator cannot exceed denominator")
            if self.sample_size != self.denominator:
                raise ValueError("rate sample_size must equal denominator")
        return self


class PublicationObservation(CalibrationModel):
    observation_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,95}$")
    case_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,95}$")
    anonymous_account_id: str = Field(pattern=r"^acct_[0-9a-f]{16,64}$")
    anonymous_content_id: str = Field(pattern=r"^content_[0-9a-f]{16,64}$")
    variant_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,95}$")
    role: ObservationRole
    published_at: datetime
    observed_from: date
    observed_to: date
    as_of_date: date
    content_type: str = Field(min_length=1)
    genre: str = Field(min_length=1)
    duration_sec: float = Field(gt=0, allow_inf_nan=False)
    traffic_source: str = Field(min_length=1)
    paid_traffic: bool
    metric_values: list[TrialMetricValue] = Field(min_length=1)
    known_confounders: list[str] = Field(min_length=1)
    source_artifact_ids: list[str] = Field(min_length=1)

    @field_validator("published_at")
    @classmethod
    def published_at_has_timezone(cls, value: datetime) -> datetime:
        return _require_timezone(value, "published_at")

    @model_validator(mode="after")
    def dates_and_metrics_are_valid(self) -> "PublicationObservation":
        if self.observed_to < self.observed_from:
            raise ValueError("observed_to must be on or after observed_from")
        if self.as_of_date < self.observed_to:
            raise ValueError("as_of_date must be on or after observed_to")
        metric_ids = [item.metric_id for item in self.metric_values]
        if len(metric_ids) != len(set(metric_ids)):
            raise ValueError("observation metric values must be unique")
        if len(self.source_artifact_ids) != len(set(self.source_artifact_ids)):
            raise ValueError("observation source artifact references must be unique")
        return self


class ComparisonPlan(CalibrationModel):
    comparison_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,95}$")
    baseline_observation_id: str = Field(min_length=1)
    candidate_observation_id: str = Field(min_length=1)
    design: StudyDesign
    declared_before_analysis: bool
    matching_dimensions: list[MatchingDimension] = Field(min_length=1)
    max_publication_gap_days: int = Field(ge=0, le=365)
    metric_ids: list[str] = Field(min_length=1)
    unresolved_confounders: list[str] = Field(default_factory=list)
    resolved_confounders: list["ConfounderResolution"] = Field(default_factory=list)
    randomization_reference: str | None = None

    @model_validator(mode="after")
    def comparison_contract_is_coherent(self) -> "ComparisonPlan":
        if self.baseline_observation_id == self.candidate_observation_id:
            raise ValueError("a comparison requires two distinct observations")
        if len(self.matching_dimensions) != len(set(self.matching_dimensions)):
            raise ValueError("matching dimensions must be unique")
        if len(self.metric_ids) != len(set(self.metric_ids)):
            raise ValueError("comparison metric ids must be unique")
        resolved_names = [item.confounder for item in self.resolved_confounders]
        if len(resolved_names) != len(set(resolved_names)):
            raise ValueError("resolved confounders must be unique")
        overlap = sorted(set(resolved_names) & set(self.unresolved_confounders))
        if overlap:
            raise ValueError(f"confounders cannot be both resolved and unresolved: {overlap}")
        if self.design == StudyDesign.RANDOMIZED_AB:
            if not self.declared_before_analysis:
                raise ValueError("randomized A/B comparisons must be declared before analysis")
            if not self.randomization_reference:
                raise ValueError("randomized A/B comparisons require a randomization reference")
        elif self.randomization_reference is not None:
            raise ValueError("randomization_reference is only valid for randomized A/B comparisons")
        return self


class ConfounderResolution(CalibrationModel):
    confounder: str = Field(min_length=1)
    method: str = Field(min_length=1)
    evidence_reference: str = Field(min_length=1)


class HumanCalibrationReview(CalibrationModel):
    status: HumanReviewStatus = HumanReviewStatus.PENDING
    reviewer_id: str | None = None
    reviewed_at: datetime | None = None
    notes: list[str] = Field(default_factory=list)

    @field_validator("reviewed_at")
    @classmethod
    def reviewed_at_has_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None:
            return _require_timezone(value, "human review reviewed_at")
        return value

    @model_validator(mode="after")
    def decision_has_attribution(self) -> "HumanCalibrationReview":
        decided = self.status in {HumanReviewStatus.CONFIRMED, HumanReviewStatus.REJECTED}
        if decided and (not self.reviewer_id or self.reviewed_at is None or not self.notes):
            raise ValueError("a human review decision requires reviewer_id, reviewed_at, and notes")
        if not decided and (self.reviewer_id is not None or self.reviewed_at is not None):
            raise ValueError("pending human review cannot have reviewer attribution")
        return self


class SourceArtifact(CalibrationModel):
    artifact_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,95}$")
    relative_path: str = Field(min_length=1)
    kind: Literal["metric_export_csv", "supporting_evidence"]
    byte_size: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("relative_path")
    @classmethod
    def path_is_relative_and_scoped(cls, value: str) -> str:
        path = PurePath(value.replace("\\", "/"))
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("source artifact path must remain relative to the authorized root")
        return value


class Phase5BTrial(CalibrationModel):
    schema_version: Literal["5B.2"] = "5B.2"
    status: Literal["frozen_submission"] = "frozen_submission"
    trial_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,95}$")
    dataset_kind: DatasetKind
    created_at: datetime
    authorization: DataUseAuthorization
    anonymization: AnonymizationReview
    metric_definitions: list[TrialMetricDefinition] = Field(min_length=1)
    observations: list[PublicationObservation] = Field(min_length=2)
    comparisons: list[ComparisonPlan] = Field(min_length=1)
    human_review: HumanCalibrationReview = Field(default_factory=HumanCalibrationReview)
    source_artifacts: list[SourceArtifact] = Field(min_length=1)
    source_bundle_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    content_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    platform_thresholds_permitted: Literal[False] = False
    automatic_rule_promotion_permitted: Literal[False] = False

    @field_validator("created_at")
    @classmethod
    def created_at_has_timezone(cls, value: datetime) -> datetime:
        return _require_timezone(value, "trial created_at")

    @model_validator(mode="after")
    def references_and_metric_contracts_resolve(self) -> "Phase5BTrial":
        if (
            self.dataset_kind == DatasetKind.AUTHORIZED_REAL_OUTCOMES
            and self.anonymization.status != AnonymizationStatus.APPLIED
        ):
            raise ValueError("authorized real outcomes require applied anonymization")

        definition_ids = [item.metric_id for item in self.metric_definitions]
        observation_ids = [item.observation_id for item in self.observations]
        content_ids = [item.anonymous_content_id for item in self.observations]
        comparison_ids = [item.comparison_id for item in self.comparisons]
        artifact_ids = [item.artifact_id for item in self.source_artifacts]
        for label, values in (
            ("metric definition", definition_ids),
            ("observation", observation_ids),
            ("anonymous content", content_ids),
            ("comparison", comparison_ids),
            ("source artifact", artifact_ids),
        ):
            if len(values) != len(set(values)):
                raise ValueError(f"duplicate {label} ids are not allowed")

        definitions = {item.metric_id: item for item in self.metric_definitions}
        observations = {item.observation_id: item for item in self.observations}
        known_artifacts = set(artifact_ids)
        artifacts_by_id = {item.artifact_id: item for item in self.source_artifacts}
        expected_metric_ids = set(definitions)
        metric_locators: list[tuple[str, int]] = []
        for observation in self.observations:
            actual_metric_ids = {item.metric_id for item in observation.metric_values}
            if actual_metric_ids != expected_metric_ids:
                missing = sorted(expected_metric_ids - actual_metric_ids)
                unknown = sorted(actual_metric_ids - expected_metric_ids)
                raise ValueError(
                    f"observation {observation.observation_id} metric coverage mismatch; "
                    f"missing={missing}, unknown={unknown}"
                )
            unknown_artifacts = sorted(set(observation.source_artifact_ids) - known_artifacts)
            if unknown_artifacts:
                raise ValueError(
                    f"observation {observation.observation_id} references unknown source artifacts: "
                    f"{unknown_artifacts}"
                )
            for metric_value in observation.metric_values:
                definition = definitions[metric_value.metric_id]
                source_artifact = artifacts_by_id.get(metric_value.source_artifact_id)
                if source_artifact is None:
                    raise ValueError(
                        f"metric {metric_value.metric_id} references unknown source artifact: "
                        f"{metric_value.source_artifact_id}"
                    )
                if source_artifact.kind != "metric_export_csv":
                    raise ValueError("metric values must reference a metric_export_csv artifact")
                metric_locators.append((metric_value.source_artifact_id, metric_value.source_row))
                if definition.kind == MetricKind.RATE:
                    if metric_value.numerator is None or metric_value.denominator is None:
                        raise ValueError("rate metrics require observed numerator/denominator values")
                    expected = metric_value.numerator / metric_value.denominator
                    if not math.isclose(metric_value.value, expected, rel_tol=0, abs_tol=1e-12):
                        raise ValueError("rate value does not match its numerator/denominator")
                    if metric_value.value > 1:
                        raise ValueError("rate metric values must be between 0 and 1")
        if len(metric_locators) != len(set(metric_locators)):
            raise ValueError("metric source artifact rows must be unique")

        for comparison in self.comparisons:
            baseline = observations.get(comparison.baseline_observation_id)
            candidate = observations.get(comparison.candidate_observation_id)
            if baseline is None:
                raise ValueError(
                    f"comparison {comparison.comparison_id} references unknown observation: "
                    f"{comparison.baseline_observation_id}"
                )
            if candidate is None:
                raise ValueError(
                    f"comparison {comparison.comparison_id} references unknown observation: "
                    f"{comparison.candidate_observation_id}"
                )
            if baseline.role != ObservationRole.BASELINE:
                raise ValueError("comparison baseline observation must have the baseline role")
            if candidate.role != ObservationRole.CANDIDATE:
                raise ValueError("comparison candidate observation must have the candidate role")
            known_confounders = set(baseline.known_confounders) | set(candidate.known_confounders)
            accounted_confounders = set(comparison.unresolved_confounders) | {
                item.confounder for item in comparison.resolved_confounders
            }
            omitted_confounders = sorted(known_confounders - accounted_confounders)
            if omitted_confounders:
                raise ValueError(
                    f"comparison {comparison.comparison_id} omitted known confounders: "
                    f"{omitted_confounders}"
                )
            unknown_metrics = sorted(set(comparison.metric_ids) - expected_metric_ids)
            if unknown_metrics:
                raise ValueError(
                    f"comparison {comparison.comparison_id} references undefined metrics: {unknown_metrics}"
                )
        return self

    def computed_source_bundle_hash(self) -> str:
        payload = [
            {
                "artifact_id": item.artifact_id,
                "relative_path": item.relative_path.replace("\\", "/"),
                "kind": item.kind,
                "byte_size": item.byte_size,
                "sha256": item.sha256,
            }
            for item in sorted(self.source_artifacts, key=lambda value: value.artifact_id)
        ]
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def verify_source_bundle_hash(self) -> bool:
        return self.source_bundle_hash == self.computed_source_bundle_hash()

    def computed_content_checksum(self) -> str:
        payload = self.model_dump(mode="json", exclude={"content_checksum"})
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def verify_content_checksum(self) -> bool:
        return self.content_checksum == self.computed_content_checksum()


class ConfidenceInterval(CalibrationModel):
    lower: float = Field(ge=0, le=1)
    upper: float = Field(ge=0, le=1)
    method: Literal["wilson_95"] = "wilson_95"


class MetricComparisonResult(CalibrationModel):
    metric_id: str
    baseline_value: float
    candidate_value: float
    absolute_delta: float
    relative_delta: float | None
    baseline_interval: ConfidenceInterval | None = None
    candidate_interval: ConfidenceInterval | None = None
    interpretation: MetricInterpretation
    inference_level: InferenceLevel
    caveats: list[str] = Field(min_length=1)


class ComparisonAudit(CalibrationModel):
    comparison_id: str
    design: StudyDesign
    comparability: ComparabilityStatus
    blockers: list[str]
    warnings: list[str]
    metric_results: list[MetricComparisonResult]


class CalibrationGates(CalibrationModel):
    authorized_real_data: bool
    anonymized: bool
    source_artifacts_verified: bool
    comparable_versions: bool
    ordinary_control_present: bool
    failure_control_present: bool
    multi_case_comparison: bool
    human_confirmation: bool


class CalibrationReport(CalibrationModel):
    schema_version: Literal["5B.2-report"] = "5B.2-report"
    trial_id: str
    dataset_kind: DatasetKind
    status: CalibrationStatus
    generated_from_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    gates: CalibrationGates
    comparisons: list[ComparisonAudit]
    blockers: list[str]
    warnings: list[str]
    platform_thresholds: list[object] = Field(default_factory=list, max_length=0)
    genre_profile_updates: list[object] = Field(default_factory=list, max_length=0)
    automatic_rule_promotion_allowed: Literal[False] = False
    product_total_score: None = None
    external_api_calls: int = Field(ge=0)
