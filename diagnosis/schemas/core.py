"""Strict V3 schemas for evidence-bound, correctable diagnosis data."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StringEnum(str, Enum):
    """JSON-friendly enum base."""


class ConfidenceLevel(StringEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class EvidenceGrade(StringEnum):
    SCRIPT_CONTENT = "E1"
    INDEPENDENT_ANNOTATION = "E2"
    BENCHMARK_PATTERN = "E3"
    OBSERVATIONAL_OUTCOME = "E4"
    CONTROLLED_CAUSAL = "E5"


class ClaimLevel(StringEnum):
    OBSERVATION = "observation"
    INTERPRETATION = "interpretation"
    RISK_HYPOTHESIS = "risk_hypothesis"
    CAUSAL_RESULT = "causal_result"


class SegmentType(StringEnum):
    DIALOGUE = "dialogue"
    NARRATION = "narration"
    ACTION = "action"
    SCENE_HEADING = "scene_heading"
    CAPTION = "caption"
    OTHER = "other"


class ChangedDimension(StringEnum):
    KNOWLEDGE = "knowledge"
    GOAL = "goal"
    CHOICE = "choice"
    RELATIONSHIP = "relationship"
    STAKES = "stakes"
    CAUSALITY = "causality"
    EMOTION = "emotion"
    PREDICTION = "prediction"
    LOCATION = "location"
    TIME = "time"


class PrimaryChannel(StringEnum):
    VISUAL = "visual"
    SPEECH = "speech"
    CAPTION = "caption"
    SOUND = "sound"
    MIXED = "mixed"


class TimingSource(StringEnum):
    EXPLICIT_TIMECODE = "explicit_timecode"
    USER_SUPPLIED = "user_supplied"
    ESTIMATED = "estimated"
    DERIVED = "derived"


class ProvenanceSource(StringEnum):
    ORIGINAL_IMPORT = "original_import"
    DETERMINISTIC_PARSER = "deterministic_parser"
    MODEL_EXTRACTION = "model_extraction"
    HUMAN_CORRECTION = "human_correction"
    DERIVED = "derived"
    EVALUATION_FIXTURE = "evaluation_fixture"


class ReviewerStance(StringEnum):
    SUPPORTS = "supports"
    OPPOSES = "opposes"
    UNCERTAIN = "uncertain"


class DisagreementStatus(StringEnum):
    CONSENSUS = "consensus"
    DISAGREEMENT = "disagreement"
    UNRESOLVED = "unresolved"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class ConfidenceAssessment(StrictModel):
    level: ConfidenceLevel
    reasons: list[str]
    calibrated: bool = False

    @field_validator("reasons")
    @classmethod
    def reasons_are_explicit(cls, value: list[str]) -> list[str]:
        cleaned = [reason.strip() for reason in value if reason.strip()]
        if not cleaned:
            raise ValueError("confidence must include at least one reason")
        return cleaned


class TimeRange(StrictModel):
    start_sec: float = Field(ge=0)
    end_sec: float = Field(ge=0)
    source: TimingSource
    confidence: ConfidenceLevel = ConfidenceLevel.LOW
    uncertainty_reasons: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def bounds_are_ordered(self) -> "TimeRange":
        if self.end_sec < self.start_sec:
            raise ValueError("end_sec must be greater than or equal to start_sec")
        return self

    def as_tuple(self) -> tuple[float, float]:
        return (self.start_sec, self.end_sec)


class Provenance(StrictModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    source_type: ProvenanceSource
    source_id: str | None = None
    actor_id: str | None = None
    method: str | None = None
    parent_revision_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def human_source_has_actor(self) -> "Provenance":
        if self.source_type == ProvenanceSource.HUMAN_CORRECTION and not self.actor_id:
            raise ValueError("human_correction provenance requires actor_id")
        return self


class ViewerState(StrictModel):
    knows: list[str]
    infers: list[str]
    expects: list[str]
    cares_about: list[str]
    open_questions: list[str]
    emotional_state: list[str]
    perceived_stakes: list[str]
    cognitive_load: str

    @field_validator("cognitive_load")
    @classmethod
    def cognitive_load_is_anchored(cls, value: str) -> str:
        if value not in {"low", "medium", "high", "unknown"}:
            raise ValueError("cognitive_load must be low, medium, high, or unknown")
        return value


def _normalize_timing_fields(data: Any) -> Any:
    if not isinstance(data, dict):
        return data
    values = dict(data)
    timing = values.get("timing")
    timing_range = values.get("timing_range_sec")
    confidence = values.get("timing_confidence")

    if timing is not None:
        timing_model = timing if isinstance(timing, TimeRange) else TimeRange.model_validate(timing)
        if timing_range is not None:
            try:
                supplied_range = tuple(float(value) for value in timing_range)
            except (TypeError, ValueError) as exc:
                raise ValueError("timing_range_sec must contain numeric bounds") from exc
            if len(supplied_range) != 2 or supplied_range != timing_model.as_tuple():
                raise ValueError("timing and timing_range_sec disagree")
        if confidence is not None:
            supplied_confidence = ConfidenceLevel(confidence)
            if supplied_confidence != timing_model.confidence:
                raise ValueError("timing and timing_confidence disagree")
        values["timing_range_sec"] = timing_model.as_tuple()
        values["timing_confidence"] = timing_model.confidence
    elif timing_range is not None:
        try:
            supplied_range = tuple(float(value) for value in timing_range)
        except (TypeError, ValueError) as exc:
            raise ValueError("timing_range_sec must contain numeric bounds") from exc
        if len(supplied_range) != 2:
            raise ValueError("timing_range_sec must contain exactly two bounds")
        start_sec, end_sec = supplied_range
        normalized_confidence = confidence or ConfidenceLevel.LOW
        values["timing"] = {
            "start_sec": start_sec,
            "end_sec": end_sec,
            "source": values.pop("timing_source", TimingSource.ESTIMATED),
            "confidence": normalized_confidence,
            "uncertainty_reasons": values.pop("timing_uncertainty_reasons", []),
        }
        values["timing_range_sec"] = supplied_range
        values["timing_confidence"] = normalized_confidence
    return values


class ScriptSegment(StrictModel):
    id: str = Field(min_length=1)
    order: int = Field(ge=0)
    segment_type: SegmentType
    speaker: str | None = None
    text: str = Field(min_length=1)
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    timing: TimeRange | None = None
    timing_range_sec: tuple[float, float] | None = None
    timing_confidence: ConfidenceLevel | None = None
    provenance: Provenance = Field(
        default_factory=lambda: Provenance(source_type=ProvenanceSource.ORIGINAL_IMPORT)
    )

    @model_validator(mode="before")
    @classmethod
    def normalize_timing(cls, data: Any) -> Any:
        if isinstance(data, dict):
            values = dict(data)
            estimated_start = values.pop("estimated_start_sec", None)
            estimated_end = values.pop("estimated_end_sec", None)
            if (estimated_start is None) != (estimated_end is None):
                raise ValueError("estimated_start_sec and estimated_end_sec must be provided together")
            if estimated_start is not None and values.get("timing") is None and values.get("timing_range_sec") is None:
                values["timing_range_sec"] = (estimated_start, estimated_end)
                values.setdefault("timing_confidence", ConfidenceLevel.LOW)
            data = values
        return _normalize_timing_fields(data)

    @model_validator(mode="after")
    def offsets_and_timing_are_consistent(self) -> "ScriptSegment":
        if self.char_end < self.char_start:
            raise ValueError("char_end must be greater than or equal to char_start")
        if self.timing is not None:
            if self.timing_range_sec != self.timing.as_tuple():
                raise ValueError("timing and timing_range_sec disagree")
            if self.timing_confidence != self.timing.confidence:
                raise ValueError("timing and timing_confidence disagree")
        elif self.timing_range_sec is not None or self.timing_confidence is not None:
            raise ValueError("timing aliases require a complete timing range")
        return self

    @property
    def estimated_start_sec(self) -> float | None:
        return self.timing.start_sec if self.timing else None

    @property
    def estimated_end_sec(self) -> float | None:
        return self.timing.end_sec if self.timing else None


class ContentBeat(StrictModel):
    id: str = Field(min_length=1)
    order: int = Field(default=0, ge=0)
    segment_ids: list[str] = Field(min_length=1)
    summary: str | None = None
    entry_state: ViewerState
    observable_action_or_evidence: list[str] = Field(min_length=1)
    exit_state: ViewerState
    changed_dimensions: list[ChangedDimension]
    causal_parent_beat_ids: list[str]
    open_loop_ids: list[str]
    closed_loop_ids: list[str]
    primary_channel: PrimaryChannel
    timing: TimeRange | None = None
    timing_range_sec: tuple[float, float] | None = None
    timing_confidence: ConfidenceLevel | None = None
    extraction_confidence: ConfidenceLevel
    provenance: Provenance | None = None

    @model_validator(mode="before")
    @classmethod
    def normalize_timing(cls, data: Any) -> Any:
        return _normalize_timing_fields(data)

    @model_validator(mode="after")
    def beat_represents_a_change(self) -> "ContentBeat":
        if not self.changed_dimensions:
            raise ValueError("a beat must declare at least one changed viewer-state dimension")
        if self.entry_state == self.exit_state:
            raise ValueError("a beat must change the viewer state")
        if self.timing is not None:
            if self.timing_range_sec != self.timing.as_tuple():
                raise ValueError("timing and timing_range_sec disagree")
            if self.timing_confidence != self.timing.confidence:
                raise ValueError("timing and timing_confidence disagree")
        elif self.timing_range_sec is not None or self.timing_confidence is not None:
            raise ValueError("timing aliases require a complete timing range")
        return self


ContentBeatV3 = ContentBeat


class DiagnosisClaim(StrictModel):
    id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    claim_level: ClaimLevel
    statement: str = Field(min_length=1)
    evidence_segment_ids: list[str]
    evidence_beat_ids: list[str] = Field(default_factory=list)
    evidence_grade: EvidenceGrade
    alternative_explanations: list[str]
    counterevidence: list[str]
    uncertainty_reasons: list[str]
    confidence: ConfidenceAssessment = Field(
        default_factory=lambda: ConfidenceAssessment(
            level=ConfidenceLevel.LOW,
            reasons=["尚未经过独立评审或人工校准"],
        )
    )
    provenance: Provenance | None = None

    @model_validator(mode="after")
    def enforce_causal_boundary(self) -> "DiagnosisClaim":
        if self.claim_level == ClaimLevel.CAUSAL_RESULT and self.evidence_grade != EvidenceGrade.CONTROLLED_CAUSAL:
            raise ValueError("causal_result requires E5 controlled or equivalently strong causal evidence")
        if not (self.evidence_segment_ids or self.evidence_beat_ids):
            raise ValueError("diagnosis claims must reference at least one segment or beat")
        return self


class ReviewerJudgment(StrictModel):
    reviewer_id: str = Field(min_length=1)
    stance: ReviewerStance
    rationale: str = Field(min_length=1)
    confidence: ConfidenceLevel


class Disagreement(StrictModel):
    id: str = Field(min_length=1)
    topic: str = Field(min_length=1)
    judgments: list[ReviewerJudgment] = Field(min_length=2)
    alternative_explanations: list[str] = Field(default_factory=list)
    status: DisagreementStatus = DisagreementStatus.CONSENSUS
    requires_human_confirmation: bool = False

    @model_validator(mode="after")
    def derive_status_without_majority_vote(self) -> "Disagreement":
        stances = {judgment.stance for judgment in self.judgments}
        decisive = stances - {ReviewerStance.UNCERTAIN}
        if ReviewerStance.UNCERTAIN in stances and not decisive:
            status = DisagreementStatus.UNRESOLVED
        elif len(decisive) > 1 or (ReviewerStance.UNCERTAIN in stances and decisive):
            status = DisagreementStatus.DISAGREEMENT
        else:
            status = DisagreementStatus.CONSENSUS
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "requires_human_confirmation", status != DisagreementStatus.CONSENSUS)
        return self


class NarrativeFact(StrictModel):
    id: str = Field(min_length=1)
    fact_type: str
    subject: str = Field(min_length=1)
    predicate: str = Field(min_length=1)
    object_value: str = Field(min_length=1)
    evidence_segment_ids: list[str] = Field(min_length=1)
    known_by: list[str] = Field(default_factory=list)
    confidence: ConfidenceAssessment
    provenance: Provenance


class DiagnosisDocument(StrictModel):
    """Cross-reference boundary for one correctable structured diagnosis snapshot."""

    segments: list[ScriptSegment]
    beats: list[ContentBeat]
    claims: list[DiagnosisClaim] = Field(default_factory=list)
    facts: list[NarrativeFact] = Field(default_factory=list)
    disagreements: list[Disagreement] = Field(default_factory=list)

    @model_validator(mode="after")
    def references_resolve(self) -> "DiagnosisDocument":
        segment_ids = [segment.id for segment in self.segments]
        beat_ids = [beat.id for beat in self.beats]
        claim_ids = [claim.id for claim in self.claims]
        fact_ids = [fact.id for fact in self.facts]
        disagreement_ids = [disagreement.id for disagreement in self.disagreements]
        self._require_unique("segment", segment_ids)
        self._require_unique("beat", beat_ids)
        self._require_unique("claim", claim_ids)
        self._require_unique("fact", fact_ids)
        self._require_unique("disagreement", disagreement_ids)
        self._require_unique("segment order", [str(segment.order) for segment in self.segments])
        self._require_unique("beat order", [str(beat.order) for beat in self.beats])
        segment_id_set = set(segment_ids)
        beat_id_set = set(beat_ids)

        for beat in self.beats:
            self._require_known("segment", beat.id, beat.segment_ids, segment_id_set)
            self._require_known("causal parent beat", beat.id, beat.causal_parent_beat_ids, beat_id_set)
            if beat.id in beat.causal_parent_beat_ids:
                raise ValueError(f"{beat.id} cannot be its own causal parent")
        for claim in self.claims:
            self._require_known("segment", claim.id, claim.evidence_segment_ids, segment_id_set)
            self._require_known("beat", claim.id, claim.evidence_beat_ids, beat_id_set)
        for fact in self.facts:
            self._require_known("segment", fact.id, fact.evidence_segment_ids, segment_id_set)
        return self

    @staticmethod
    def _require_unique(label: str, values: list[str]) -> None:
        if len(values) != len(set(values)):
            raise ValueError(f"duplicate {label} ids are not allowed")

    @staticmethod
    def _require_known(label: str, owner_id: str, references: list[str], known: set[str]) -> None:
        missing = sorted(set(references) - known)
        if missing:
            raise ValueError(f"{owner_id} references unknown {label} ids: {missing}")
