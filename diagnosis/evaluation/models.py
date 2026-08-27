"""Compact schemas for replayable development and frozen blind fixtures."""

from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class EvaluationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class AnnotatedSegment(EvaluationModel):
    id: str
    segment_type: str


class AnnotatedBeat(EvaluationModel):
    id: str
    timing_range_sec: tuple[float, float]
    evidence_segment_ids: list[str]


class AnnotatedClaim(EvaluationModel):
    id: str
    evidence_segment_ids: list[str]


class EvaluationSnapshot(EvaluationModel):
    segments: list[AnnotatedSegment]
    beats: list[AnnotatedBeat]
    claims: list[AnnotatedClaim]


class ExpertAnnotation(EvaluationModel):
    annotator_id: str
    labels: dict[str, str]
    reasons: dict[str, str]


class EvaluationCase(EvaluationModel):
    case_id: str
    genre: str
    duration_bucket_sec: int
    quality_bucket: Literal["strong", "average", "weak"]
    problem_tags: list[str]
    expression_tags: list[str]
    source_text: str
    gold: EvaluationSnapshot
    prediction: EvaluationSnapshot
    expert_annotations: list[ExpertAnnotation] = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def annotations_are_independent_and_reasoned(self) -> "EvaluationCase":
        annotator_ids = [annotation.annotator_id for annotation in self.expert_annotations]
        if len(annotator_ids) != len(set(annotator_ids)):
            raise ValueError("expert annotations require distinct annotator_id values")
        for annotation in self.expert_annotations:
            missing_reasons = set(annotation.labels) - set(annotation.reasons)
            if missing_reasons:
                raise ValueError(
                    f"{annotation.annotator_id} has labels without reasons: {sorted(missing_reasons)}"
                )
        return self


class EvaluationFixture(EvaluationModel):
    fixture_version: str
    codebook_version: str
    split: Literal["development", "blind"]
    frozen: bool
    content_checksum: str | None = None
    cases: list[EvaluationCase] = Field(min_length=1)

    def computed_content_checksum(self) -> str:
        payload = self.model_dump(mode="json", exclude={"content_checksum"})
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def verify_content_checksum(self) -> bool:
        return self.content_checksum is not None and self.content_checksum == self.computed_content_checksum()


class EvaluationReport(EvaluationModel):
    case_count: int
    segment_type_accuracy: float
    mean_beat_timing_iou: float
    evidence_reference_integrity: float
    invalid_evidence_references: list[str]
    annotator_disagreement_rate: float
    categorical_cohen_kappa: float | None
    external_api_calls: int = Field(ge=0)
