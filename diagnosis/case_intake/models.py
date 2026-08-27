"""Strict, versioned contracts for offline Phase 5A case intake."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from diagnosis.schemas import ClaimLevel, EvidenceGrade


class StringEnum(str, Enum):
    """JSON-friendly enum base."""


class RuleStatus(StringEnum):
    HYPOTHESIS = "hypothesis"
    CASE_ONLY = "case_only"
    REJECTED_AS_RULE = "rejected_as_rule"


class StatementType(StringEnum):
    OBSERVABLE_FACT = "observable_fact"
    REVIEWER_CLAIM = "reviewer_claim"
    SYSTEM_INFERENCE = "system_inference"
    UNKNOWN = "unknown"


class AnonymizationStatus(StringEnum):
    NOT_REQUIRED = "not_required"
    APPLIED = "applied"
    NOT_ASSESSED = "not_assessed"


class TemporalBasis(StringEnum):
    ORIGINAL_MEDIA = "original_media"
    SYNCHRONIZED_OVERLAY = "synchronized_overlay"
    SAMPLED_FRAME = "sampled_frame"
    CONTACT_SHEET = "contact_sheet"


class CaseIntakeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class CaseSource(CaseIntakeModel):
    source_type: Literal["authorized_local_case"] = "authorized_local_case"
    source_url: str | None = None
    source_label: str = Field(min_length=1)
    captured_at_basis: str = Field(min_length=1)


class AuthorizationScope(CaseIntakeModel):
    scope_id: str = Field(min_length=1)
    scope_root_id: Literal["case_one", "case_two"]
    allowed_operations: list[Literal["read_local", "hash_verify", "derive_case_card"]] = Field(
        min_length=1
    )
    external_network_allowed: Literal[False] = False
    external_upload_allowed: Literal[False] = False
    public_redistribution_allowed: Literal[False] = False

    @model_validator(mode="after")
    def all_intake_operations_are_explicit(self) -> "AuthorizationScope":
        required = {"read_local", "hash_verify", "derive_case_card"}
        if set(self.allowed_operations) != required or len(self.allowed_operations) != len(required):
            raise ValueError("authorization must explicitly allow exactly the Phase 5A intake operations")
        return self


class Anonymization(CaseIntakeModel):
    status: AnonymizationStatus
    rationale: str = Field(min_length=1)
    public_export_allowed: Literal[False] = False


class ArtifactRecord(CaseIntakeModel):
    id: str = Field(min_length=1)
    root_id: Literal["case_one", "case_two"]
    relative_path: str = Field(min_length=1)
    media_type: Literal["text", "video", "image"]
    byte_size: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class TemporalEvidence(CaseIntakeModel):
    start_sec: float = Field(ge=0)
    end_sec: float = Field(ge=0)
    basis: TemporalBasis
    sampling_interval_sec: float | None = Field(default=None, gt=0)
    temporal_resolution_sec: float = Field(gt=0)

    @model_validator(mode="after")
    def timing_matches_sampling_density(self) -> "TemporalEvidence":
        if self.end_sec < self.start_sec:
            raise ValueError("end_sec must be greater than or equal to start_sec")
        sampled = self.basis in {TemporalBasis.SAMPLED_FRAME, TemporalBasis.CONTACT_SHEET}
        if sampled and self.sampling_interval_sec is None:
            raise ValueError("sampled evidence requires a sampling interval")
        if (
            sampled
            and self.sampling_interval_sec is not None
            and self.temporal_resolution_sec < self.sampling_interval_sec
        ):
            raise ValueError("temporal resolution cannot be finer than the sampling interval")
        if not sampled and self.sampling_interval_sec is not None:
            raise ValueError("sampling_interval_sec is only valid for sampled evidence")
        return self


class EvidenceLocation(CaseIntakeModel):
    id: str = Field(min_length=1)
    artifact_id: str = Field(min_length=1)
    evidence_kind: Literal[
        "source_text",
        "original_media",
        "synchronized_table",
        "thumbnail",
        "analysis_crop",
    ]
    locator: str = Field(min_length=1)
    observation: str = Field(min_length=1)
    temporal: TemporalEvidence | None = None


class CaseStatement(CaseIntakeModel):
    id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    statement_type: StatementType
    claim_level: ClaimLevel
    evidence_grade: EvidenceGrade
    evidence_location_ids: list[str] = Field(min_length=1)
    attribution: str = Field(min_length=1)
    alternative_explanations: list[str] = Field(default_factory=list)
    uncertainty_reasons: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def causal_claim_requires_e5(self) -> "CaseStatement":
        if self.claim_level == ClaimLevel.CAUSAL_RESULT and self.evidence_grade != EvidenceGrade.CONTROLLED_CAUSAL:
            raise ValueError("causal_result requires E5 evidence")
        return self


class RewriteOperation(CaseIntakeModel):
    id: str = Field(min_length=1)
    operation: Literal["delete", "compress", "frontload", "reorder", "enhance", "preserve", "format"]
    description: str = Field(min_length=1)
    evidence_location_ids: list[str]
    status: Literal["observed_in_case", "reviewer_proposed", "not_present"]


class BeforeAfterExample(CaseIntakeModel):
    id: str = Field(min_length=1)
    before: str = Field(min_length=1)
    after: str = Field(min_length=1)
    evidence_location_ids: list[str]
    verified_effect: Literal[False] = False


class TransferableMechanism(CaseIntakeModel):
    id: str = Field(min_length=1)
    mechanism: str = Field(min_length=1)
    evidence_location_ids: list[str] = Field(min_length=1)
    target_mappings: list[str] = Field(min_length=1)
    candidate_status: Literal[RuleStatus.HYPOTHESIS, RuleStatus.CASE_ONLY]
    limitations: list[str] = Field(min_length=1)


class PerformanceMetric(CaseIntakeModel):
    metric_id: str = Field(min_length=1)
    value: float
    unit: str = Field(min_length=1)
    measured_from: datetime
    measured_to: datetime
    scope: str = Field(min_length=1)
    provenance_artifact_ids: list[str] = Field(min_length=1)
    confounders: list[str] = Field(min_length=1)

    @field_validator("measured_from", "measured_to")
    @classmethod
    def metric_dates_include_timezone(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("performance metric datetimes must include a timezone")
        return value

    @model_validator(mode="after")
    def metric_dates_are_ordered(self) -> "PerformanceMetric":
        if self.measured_to < self.measured_from:
            raise ValueError("measured_to must be on or after measured_from")
        return self


class PerformanceData(CaseIntakeModel):
    status: Literal["authorized_observational", "authorized_controlled"]
    metrics: list[PerformanceMetric] = Field(min_length=1)
    anonymized: bool
    invalidation_conditions: list[str] = Field(min_length=1)


class CaseProvenance(CaseIntakeModel):
    intake_method: Literal["offline_manual_case_intake"] = "offline_manual_case_intake"
    actor_id: str = Field(min_length=1)
    created_at: datetime
    source_scope_id: str = Field(min_length=1)
    derivation_notes: list[str] = Field(min_length=1)

    @field_validator("created_at")
    @classmethod
    def created_at_includes_timezone(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("provenance created_at must include a timezone")
        return value


class CaseCard(CaseIntakeModel):
    schema_version: Literal["5A.1"] = "5A.1"
    case_id: str = Field(min_length=1)
    source: CaseSource
    captured_at: datetime
    content_type: Literal["script_breakdown", "video_breakdown"]
    platform: Literal["douyin"]
    original_script_or_excerpt: str | None = None
    summary: str = Field(min_length=1)
    reviewer_claims: list[CaseStatement]
    evidence_locations: list[EvidenceLocation] = Field(min_length=1)
    rewrite_operations: list[RewriteOperation]
    before_after: list[BeforeAfterExample]
    observable_strengths: list[CaseStatement]
    possible_weaknesses: list[CaseStatement]
    unknowns: list[CaseStatement] = Field(min_length=1)
    performance_data: PerformanceData | None = None
    transferable_mechanisms: list[TransferableMechanism]
    surface_patterns_not_to_copy: list[CaseStatement] = Field(min_length=1)
    evidence_grade: Literal[EvidenceGrade.SCRIPT_CONTENT] = EvidenceGrade.SCRIPT_CONTENT
    rule_status: Literal[RuleStatus.CASE_ONLY, RuleStatus.REJECTED_AS_RULE]
    provenance: CaseProvenance
    authorization: AuthorizationScope
    anonymization: Anonymization
    artifacts: list[ArtifactRecord] = Field(min_length=1)
    frozen: Literal[True] = True
    source_bundle_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    content_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("captured_at")
    @classmethod
    def captured_at_includes_timezone(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("captured_at must include a timezone")
        return value

    @model_validator(mode="after")
    def references_and_epistemic_types_are_valid(self) -> "CaseCard":
        artifact_ids = [artifact.id for artifact in self.artifacts]
        location_ids = [location.id for location in self.evidence_locations]
        if len(artifact_ids) != len(set(artifact_ids)):
            raise ValueError("duplicate artifact ids are not allowed")
        if len(location_ids) != len(set(location_ids)):
            raise ValueError("duplicate evidence location ids are not allowed")
        known_artifacts = set(artifact_ids)
        known_locations = set(location_ids)
        for artifact in self.artifacts:
            if artifact.root_id != self.authorization.scope_root_id:
                raise ValueError("artifact root must match the authorized case root")
        for location in self.evidence_locations:
            if location.artifact_id not in known_artifacts:
                raise ValueError(f"{location.id} references unknown artifact: {location.artifact_id}")

        groups = (
            ("reviewer_claims", self.reviewer_claims, StatementType.REVIEWER_CLAIM),
            ("observable_strengths", self.observable_strengths, StatementType.OBSERVABLE_FACT),
            ("possible_weaknesses", self.possible_weaknesses, StatementType.SYSTEM_INFERENCE),
            ("unknowns", self.unknowns, StatementType.UNKNOWN),
        )
        for label, statements, expected_type in groups:
            for statement in statements:
                if statement.statement_type != expected_type:
                    raise ValueError(f"{label} requires {expected_type.value} statements")
                self._require_locations(statement.id, statement.evidence_location_ids, known_locations)
                if statement.evidence_grade != self.evidence_grade:
                    raise ValueError("case statements cannot exceed the case evidence grade")
        for statement in self.surface_patterns_not_to_copy:
            self._require_locations(statement.id, statement.evidence_location_ids, known_locations)
            if statement.evidence_grade != self.evidence_grade:
                raise ValueError("surface-pattern statements cannot exceed the case evidence grade")
        for operation in self.rewrite_operations:
            self._require_locations(operation.id, operation.evidence_location_ids, known_locations)
        for example in self.before_after:
            self._require_locations(example.id, example.evidence_location_ids, known_locations)
        for mechanism in self.transferable_mechanisms:
            self._require_locations(mechanism.id, mechanism.evidence_location_ids, known_locations)
        if self.performance_data is not None:
            raise ValueError("E1 Phase 5A cards cannot contain performance_data")
        return self

    @staticmethod
    def _require_locations(owner: str, references: list[str], known: set[str]) -> None:
        missing = sorted(set(references) - known)
        if missing:
            raise ValueError(f"{owner} references unknown evidence locations: {missing}")

    def computed_source_bundle_hash(self) -> str:
        payload = [
            {
                "id": artifact.id,
                "root_id": artifact.root_id,
                "relative_path": artifact.relative_path.replace("\\", "/"),
                "byte_size": artifact.byte_size,
                "sha256": artifact.sha256,
            }
            for artifact in sorted(self.artifacts, key=lambda item: item.id)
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


class CandidateGates(CaseIntakeModel):
    human_confirmation: Literal[False] = False
    multi_case_comparison: Literal[False] = False
    real_data_calibration: Literal[False] = False


class LearningCandidate(CaseIntakeModel):
    id: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    mechanism_id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    status: Literal[RuleStatus.HYPOTHESIS, RuleStatus.CASE_ONLY]
    evidence_grade: Literal[EvidenceGrade.SCRIPT_CONTENT] = EvidenceGrade.SCRIPT_CONTENT
    evidence_location_ids: list[str] = Field(min_length=1)
    target_mappings: list[str] = Field(min_length=1)
    limitations: list[str] = Field(min_length=1)
    gates: CandidateGates = Field(default_factory=CandidateGates)
    promotion_allowed: Literal[False] = False


class CaseRegressionQueueItem(CaseIntakeModel):
    id: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    candidate_id: str = Field(min_length=1)
    status: Literal["queued"] = "queued"
    purpose: Literal["multi_case_comparison", "format_regression"]
    evidence_location_ids: list[str] = Field(min_length=1)
    requires_human_confirmation: Literal[True] = True
    requires_real_data_calibration: Literal[True] = True


class CaseSummary(CaseIntakeModel):
    case_id: str
    evidence_grade: EvidenceGrade
    rule_status: RuleStatus
    mechanism_count: int = Field(ge=0)
    performance_data_present: bool
    frozen: bool


class LearningReport(CaseIntakeModel):
    schema_version: Literal["5A.1"] = "5A.1"
    case_count: int = Field(ge=0)
    cases: list[CaseSummary]
    candidates: list[LearningCandidate]
    regression_queue: list[CaseRegressionQueueItem]
    rejected_as_rules: list[str]
    phase5b_contract_version: str
    phase5b_blockers: list[str] = Field(min_length=1)
    product_total_score: None = None
    external_api_calls: Literal[0] = 0

    @model_validator(mode="after")
    def report_counts_and_references_resolve(self) -> "LearningReport":
        if self.case_count != len(self.cases):
            raise ValueError("case_count must match the case summaries")
        candidate_ids = [candidate.id for candidate in self.candidates]
        queue_ids = [item.id for item in self.regression_queue]
        if len(candidate_ids) != len(set(candidate_ids)):
            raise ValueError("duplicate learning candidate ids are not allowed")
        if len(queue_ids) != len(set(queue_ids)):
            raise ValueError("duplicate case regression queue ids are not allowed")
        unknown = sorted({item.candidate_id for item in self.regression_queue} - set(candidate_ids))
        if unknown:
            raise ValueError(f"regression queue references unknown candidates: {unknown}")
        return self


class MetricDefinition(CaseIntakeModel):
    metric_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    operational_definition: str = Field(min_length=1)
    numerator: str | None = None
    denominator: str | None = None
    unit: str = Field(min_length=1)
    observation_window: str = Field(min_length=1)
    applicable_scope: str = Field(min_length=1)
    invalidation_conditions: list[str] = Field(min_length=1)
    confounders: list[str] = Field(min_length=1)
    forbidden_inferences: list[str] = Field(min_length=1)


class Phase5BMetricValue(CaseIntakeModel):
    metric_id: str = Field(min_length=1)
    value: float


class Phase5BSubmission(CaseIntakeModel):
    dataset_id: str = Field(min_length=1)
    metric_values: list[Phase5BMetricValue] = Field(min_length=1)
    observed_from: date
    observed_to: date
    as_of_date: date
    timezone: str = Field(min_length=1)
    applicable_scope: str = Field(min_length=1)
    authorization_reference: str = Field(min_length=1)
    anonymization_status: AnonymizationStatus
    invalidation_conditions: list[str] = Field(min_length=1)
    confounders: list[str] = Field(min_length=1)
    source_content_hashes: list[str] = Field(min_length=1)

    @field_validator("source_content_hashes")
    @classmethod
    def hashes_are_sha256(cls, values: list[str]) -> list[str]:
        if any(len(value) != 64 or any(char not in "0123456789abcdef" for char in value) for value in values):
            raise ValueError("source_content_hashes must contain lowercase SHA-256 values")
        return values

    @model_validator(mode="after")
    def dates_are_ordered(self) -> "Phase5BSubmission":
        if self.observed_to < self.observed_from:
            raise ValueError("observed_to must be on or after observed_from")
        if self.as_of_date < self.observed_to:
            raise ValueError("as_of_date must be on or after observed_to")
        return self


class Phase5BDataContract(CaseIntakeModel):
    contract_version: Literal["5B.1"] = "5B.1"
    status: Literal["definition_only"] = "definition_only"
    metric_definitions: list[MetricDefinition] = Field(min_length=1)
    required_submission_fields: list[str] = Field(min_length=1)
    submission: Phase5BSubmission | None = None
    platform_thresholds_permitted: Literal[False] = False

    @model_validator(mode="after")
    def submission_metrics_match_definitions(self) -> "Phase5BDataContract":
        metric_ids = [definition.metric_id for definition in self.metric_definitions]
        if len(metric_ids) != len(set(metric_ids)):
            raise ValueError("duplicate metric definitions are not allowed")
        if self.submission is not None:
            submitted = [metric.metric_id for metric in self.submission.metric_values]
            if len(submitted) != len(set(submitted)):
                raise ValueError("duplicate submitted metric values are not allowed")
            unknown = sorted(set(submitted) - set(metric_ids))
            if unknown:
                raise ValueError(f"submission references undefined metrics: {unknown}")
        return self
