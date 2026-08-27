"""Strict contracts for the offline Phase 3 constrained rewrite loop."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from diagnosis.schemas import DiagnosisDocument, Provenance, ProvenanceSource


class StringEnum(str, Enum):
    """JSON-friendly enum base."""


class RewriteMode(StringEnum):
    CONSERVATIVE = "conservative"
    BALANCED = "balanced"
    HIGH_STIMULUS = "high_stimulus"
    KEEP_ORIGINAL = "keep_original"


class FactOrigin(StringEnum):
    SOURCE = "source"
    AI_ADDED = "ai_added"


class ComparisonDimension(StringEnum):
    OPENING_COMPREHENSION = "opening_comprehension"
    VIEWING_TASK = "viewing_task"
    FUNCTIONLESS_CONTENT = "functionless_content"
    CAUSAL_PAYOFF = "causal_payoff"
    CHARACTER_AND_STYLE = "character_and_style"
    COST_AND_CONTINUITY = "cost_and_continuity"


class FeedbackDecision(StringEnum):
    ACCEPT = "accept"
    REJECT = "reject"


class Phase3Model(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class LockConfirmation(Phase3Model):
    confirmed: bool
    actor_id: str = Field(min_length=1)
    confirmed_at: datetime
    provenance: Provenance

    @model_validator(mode="after")
    def confirmation_is_explicit_human_action(self) -> "LockConfirmation":
        if not self.confirmed:
            raise ValueError("canon and style locks must be confirmed before rewrite")
        if self.provenance.source_type != ProvenanceSource.HUMAN_CORRECTION:
            raise ValueError("lock confirmation must have human_correction provenance")
        if self.provenance.actor_id != self.actor_id:
            raise ValueError("lock confirmation actor must match provenance actor")
        return self


class CanonLock(Phase3Model):
    characters: list[str]
    character_identities: dict[str, str]
    abilities: dict[str, list[str]]
    relationships: dict[str, str]
    known_information: dict[str, list[str]]
    world_rules: list[str]
    timeline: list[str]
    props: list[str]
    injuries: list[str]
    required_lines: list[str]
    required_events: list[str]
    commercial_requirements: list[str]

    @model_validator(mode="after")
    def character_scoped_locks_reference_known_characters(self) -> "CanonLock":
        known = set(self.characters)
        scoped = set(self.character_identities) | set(self.abilities) | set(self.known_information)
        missing = sorted(scoped - known)
        if missing:
            raise ValueError(f"character-scoped canon locks reference unknown characters: {missing}")
        return self


class StyleLock(Phase3Model):
    reference_samples: list[str] = Field(min_length=1)
    forbidden_patterns: list[str]
    max_stimulus_level: int = Field(ge=0, le=3)
    preserve_register: str = Field(min_length=1)


class ConstraintBundle(Phase3Model):
    canon: CanonLock
    style: StyleLock
    confirmation: LockConfirmation


class RewriteRequest(Phase3Model):
    source_document: DiagnosisDocument
    target_issue_ids: list[str] = Field(min_length=1)
    constraints: ConstraintBundle

    @field_validator("target_issue_ids")
    @classmethod
    def issue_ids_are_unique(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("target issue ids must be unique")
        return value


class RewriteOperation(Phase3Model):
    id: str = Field(min_length=1)
    operation_type: str = Field(min_length=1)
    description: str = Field(min_length=1)
    target_segment_ids: list[str]
    target_issue_ids: list[str] = Field(min_length=1)


class CandidateFact(Phase3Model):
    id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    origin: FactOrigin
    source_segment_ids: list[str] = Field(default_factory=list)
    provenance: Provenance

    @model_validator(mode="after")
    def added_fact_has_explicit_generation_provenance(self) -> "CandidateFact":
        if self.origin == FactOrigin.SOURCE:
            if not self.source_segment_ids:
                raise ValueError("source facts must reference at least one source segment")
        else:
            if self.provenance.source_type != ProvenanceSource.DERIVED:
                raise ValueError("AI-added facts require derived provenance")
            if self.provenance.method != "deterministic_phase3_candidate_generation":
                raise ValueError("AI-added facts require the candidate generation method")
            if not self.provenance.parent_revision_ids:
                raise ValueError("AI-added facts require source parent revision ids")
        return self


class ConstraintViolation(Phase3Model):
    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    evidence: list[str] = Field(min_length=1)
    blocking: bool = True


class ConstraintReview(Phase3Model):
    checks_performed: list[str] = Field(min_length=1)
    violations: list[ConstraintViolation]
    eligible: bool = True

    @model_validator(mode="after")
    def eligibility_fails_closed(self) -> "ConstraintReview":
        object.__setattr__(self, "eligible", not any(item.blocking for item in self.violations))
        return self


class RewriteCandidate(Phase3Model):
    id: str = Field(min_length=1)
    mode: RewriteMode
    generation_context_id: str = Field(min_length=1)
    rendered_script: str = Field(min_length=1)
    operations: list[RewriteOperation] = Field(min_length=1)
    facts: list[CandidateFact]
    character_mentions: list[str]
    represented_events: list[str]
    knowledge_uses: dict[str, list[str]]
    stimulus_level: int = Field(ge=0, le=3)
    constraint_review: ConstraintReview
    provenance: Provenance


class ComparisonPass(Phase3Model):
    pass_index: int = Field(ge=1, le=2)
    presentation: dict[Literal["A", "B"], str]
    dimension: ComparisonDimension
    preferred_candidate_id: str | None
    rationale: str = Field(min_length=1)
    provenance: Provenance

    @model_validator(mode="after")
    def presentation_is_anonymous_and_preference_resolves(self) -> "ComparisonPass":
        if set(self.presentation) != {"A", "B"}:
            raise ValueError("comparison presentation must contain anonymous A and B labels")
        if len(set(self.presentation.values())) != 2:
            raise ValueError("comparison requires two different candidates")
        if self.preferred_candidate_id is not None and self.preferred_candidate_id not in self.presentation.values():
            raise ValueError("preferred candidate must be one of the presented candidates")
        return self


class PairwiseComparison(Phase3Model):
    id: str = Field(min_length=1)
    candidate_ids: tuple[str, str]
    comparison_context_id: str = Field(min_length=1)
    passes: list[ComparisonPass] = Field(min_length=2, max_length=2)
    position_consistent: bool = False

    @model_validator(mode="after")
    def order_is_swapped_and_consistency_is_reported(self) -> "PairwiseComparison":
        first, second = self.passes
        if first.pass_index != 1 or second.pass_index != 2:
            raise ValueError("comparison passes must be ordered 1 then 2")
        if first.dimension != second.dimension:
            raise ValueError("swapped passes must assess one identical dimension")
        if first.presentation["A"] != second.presentation["B"] or first.presentation["B"] != second.presentation["A"]:
            raise ValueError("second comparison pass must swap A and B")
        if set(self.candidate_ids) != set(first.presentation.values()):
            raise ValueError("comparison candidate ids must match the presented pair")
        consistent = first.preferred_candidate_id == second.preferred_candidate_id
        object.__setattr__(self, "position_consistent", consistent)
        return self


class RewriteReport(Phase3Model):
    ruleset_version: str = Field(min_length=1)
    source_document_checksum: str = Field(min_length=64, max_length=64)
    target_issue_ids: list[str]
    constraints: ConstraintBundle
    candidates: list[RewriteCandidate] = Field(min_length=4)
    eligible_candidate_ids: list[str] = Field(min_length=1)
    comparison_dimensions: list[ComparisonDimension] = Field(min_length=1)
    comparisons: list[PairwiseComparison]
    product_total_score: None = None
    external_api_calls: int = Field(default=0, ge=0)
    provenance: Provenance

    @model_validator(mode="after")
    def report_references_only_eligible_candidates(self) -> "RewriteReport":
        candidates = {candidate.id: candidate for candidate in self.candidates}
        if len(candidates) != len(self.candidates):
            raise ValueError("candidate ids must be unique")
        modes = [candidate.mode for candidate in self.candidates]
        if len(modes) != len(set(modes)) or set(modes) != set(RewriteMode):
            raise ValueError("rewrite report requires exactly one candidate for each rewrite mode")
        if len(self.comparison_dimensions) != len(set(self.comparison_dimensions)):
            raise ValueError("comparison dimensions must be unique")
        missing = sorted(set(self.eligible_candidate_ids) - set(candidates))
        if missing:
            raise ValueError(f"eligible list references unknown candidates: {missing}")
        expected = {candidate.id for candidate in self.candidates if candidate.constraint_review.eligible}
        if set(self.eligible_candidate_ids) != expected:
            raise ValueError("eligible candidate ids must exactly match passing constraint reviews")
        compared = {item for comparison in self.comparisons for item in comparison.candidate_ids}
        if not compared.issubset(expected):
            raise ValueError("rejected candidates cannot enter blind comparison")
        if len(expected) > 1 and compared != expected:
            raise ValueError("every eligible candidate must enter blind comparison")
        generator_contexts = {candidate.generation_context_id for candidate in self.candidates}
        comparator_contexts = {comparison.comparison_context_id for comparison in self.comparisons}
        if generator_contexts.intersection(comparator_contexts):
            raise ValueError("generator and comparator contexts must be isolated")
        return self


class FeedbackEntry(Phase3Model):
    id: str = Field(min_length=1)
    candidate_id: str = Field(min_length=1)
    decision: FeedbackDecision
    reason: str = Field(min_length=1)
    actor_id: str = Field(min_length=1)
    revision: int = Field(ge=1)
    previous_feedback_id: str | None = None
    provenance: Provenance
