"""Stable Phase 2 contracts for an evidence-bound diagnostic report."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from diagnosis.schemas import (
    ConfidenceAssessment,
    DiagnosisClaim,
    DiagnosisDocument,
    Disagreement,
    DisagreementStatus,
    Provenance,
    ReviewerJudgment,
    ReviewerStance,
)


class StringEnum(str, Enum):
    """JSON-friendly enum base."""


class ExpertPerspective(StringEnum):
    OPENING_PROMISE = "opening_promise"
    CAUSAL_ACTION = "causal_action"
    INFORMATION_PROGRESS = "information_progress"
    EMOTIONAL_PAYOFF = "emotional_payoff"
    AUDIOVISUAL_FEASIBILITY = "audiovisual_feasibility"


class IssuePriority(StringEnum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class MVPModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class EvidenceBoundStatement(MVPModel):
    statement: str = Field(min_length=1)
    evidence_segment_ids: list[str] = Field(default_factory=list)
    evidence_beat_ids: list[str] = Field(default_factory=list)
    provenance: Provenance

    @model_validator(mode="after")
    def evidence_is_locatable(self) -> "EvidenceBoundStatement":
        if not (self.evidence_segment_ids or self.evidence_beat_ids):
            raise ValueError("evidence-bound statements require at least one segment or beat")
        return self


class DiagnosticChain(MVPModel):
    observation: DiagnosisClaim
    interpretation: DiagnosisClaim
    risk_hypothesis: DiagnosisClaim
    action: EvidenceBoundStatement
    verification: EvidenceBoundStatement

    @model_validator(mode="after")
    def claim_levels_and_provenance_are_explicit(self) -> "DiagnosticChain":
        expected = (
            (self.observation, "observation"),
            (self.interpretation, "interpretation"),
            (self.risk_hypothesis, "risk_hypothesis"),
        )
        for claim, claim_level in expected:
            if claim.claim_level != claim_level:
                raise ValueError(f"diagnostic chain requires {claim_level} in its matching slot")
            if claim.provenance is None:
                raise ValueError("all diagnostic claims require provenance")
        return self


class ExpertFinding(MVPModel):
    id: str = Field(min_length=1)
    expert_id: str = Field(min_length=1)
    perspective: ExpertPerspective
    rule_id: str = Field(min_length=1)
    chain: DiagnosticChain
    confidence: ConfidenceAssessment
    provenance: Provenance


class ExpertRun(MVPModel):
    expert_id: str = Field(min_length=1)
    perspective: ExpertPerspective
    context_isolation_id: str = Field(min_length=1)
    finding_ids: list[str]
    provenance: Provenance


class CounterReview(MVPModel):
    id: str = Field(min_length=1)
    finding_id: str = Field(min_length=1)
    reviewer_id: str = Field(min_length=1)
    stance: ReviewerStance
    rationale: EvidenceBoundStatement
    alternative_explanations: list[str] = Field(min_length=1)
    counterevidence: list[str] = Field(default_factory=list)
    confidence: ConfidenceAssessment
    provenance: Provenance


class ConsensusIssue(MVPModel):
    id: str = Field(min_length=1)
    rule_id: str = Field(min_length=1)
    finding_ids: list[str] = Field(min_length=1)
    evidence_segment_ids: list[str] = Field(default_factory=list)
    evidence_beat_ids: list[str] = Field(default_factory=list)
    judgments: list[ReviewerJudgment] = Field(min_length=2)
    status: DisagreementStatus
    requires_human_confirmation: bool
    alternative_explanations: list[str]
    confidence: ConfidenceAssessment
    priority: IssuePriority
    provenance: Provenance

    @model_validator(mode="after")
    def issue_is_evidence_bound(self) -> "ConsensusIssue":
        if not (self.evidence_segment_ids or self.evidence_beat_ids):
            raise ValueError("aggregated issues require locatable evidence")
        reviewer_ids = [judgment.reviewer_id for judgment in self.judgments]
        if len(reviewer_ids) != len(set(reviewer_ids)):
            raise ValueError("aggregated issue judgments require distinct reviewers")
        return self


class DiagnosticMVPReport(MVPModel):
    ruleset_version: Literal["0.1-explicit"] = "0.1-explicit"
    source_document: DiagnosisDocument
    expert_runs: list[ExpertRun]
    findings: list[ExpertFinding]
    counter_reviews: list[CounterReview]
    issues: list[ConsensusIssue]
    top_bottleneck_issue_ids: list[str] = Field(max_length=3)
    product_total_score: None = None
    external_api_calls: int = Field(ge=0)
    provenance: Provenance

    @model_validator(mode="after")
    def report_references_resolve(self) -> "DiagnosticMVPReport":
        segment_ids = {segment.id for segment in self.source_document.segments}
        beat_ids = {beat.id for beat in self.source_document.beats}
        finding_ids = {finding.id for finding in self.findings}
        review_finding_ids = [review.finding_id for review in self.counter_reviews]
        review_ids = [review.id for review in self.counter_reviews]
        issue_ids = {issue.id for issue in self.issues}

        if len(finding_ids) != len(self.findings):
            raise ValueError("duplicate finding ids are not allowed")
        if len(issue_ids) != len(self.issues):
            raise ValueError("duplicate issue ids are not allowed")
        if len(review_ids) != len(set(review_ids)):
            raise ValueError("duplicate counter review ids are not allowed")

        run_perspectives = [run.perspective for run in self.expert_runs]
        if len(run_perspectives) != len(set(run_perspectives)):
            raise ValueError("expert perspectives must run exactly once")
        if set(run_perspectives) != set(ExpertPerspective):
            raise ValueError("all independent expert perspectives must run")
        run_expert_ids = [run.expert_id for run in self.expert_runs]
        isolation_ids = [run.context_isolation_id for run in self.expert_runs]
        if len(run_expert_ids) != len(set(run_expert_ids)):
            raise ValueError("independent expert runs require distinct expert ids")
        if len(isolation_ids) != len(set(isolation_ids)):
            raise ValueError("independent expert runs require distinct isolation ids")
        run_finding_ids = [finding_id for run in self.expert_runs for finding_id in run.finding_ids]
        if len(run_finding_ids) != len(set(run_finding_ids)) or set(run_finding_ids) != finding_ids:
            raise ValueError("each finding must belong to exactly one expert run")
        run_by_finding = {
            finding_id: run for run in self.expert_runs for finding_id in run.finding_ids
        }
        for finding in self.findings:
            run = run_by_finding[finding.id]
            if finding.expert_id != run.expert_id or finding.perspective != run.perspective:
                raise ValueError(f"{finding.id} does not match its expert run")
        if len(review_finding_ids) != len(set(review_finding_ids)) or set(review_finding_ids) != finding_ids:
            raise ValueError("each finding requires exactly one counter review")
        reviews_by_finding = {review.finding_id: review for review in self.counter_reviews}
        for issue in self.issues:
            self._require_known("finding", issue.id, issue.finding_ids, finding_ids)
        issue_finding_ids = [finding_id for issue in self.issues for finding_id in issue.finding_ids]
        if len(issue_finding_ids) != len(set(issue_finding_ids)) or set(issue_finding_ids) != finding_ids:
            raise ValueError("each finding must be aggregated into exactly one issue")
        for issue in self.issues:
            source_findings = [
                finding for finding in self.findings if finding.id in issue.finding_ids
            ]
            source_rules = {finding.rule_id for finding in source_findings}
            if source_rules != {issue.rule_id}:
                raise ValueError(f"{issue.id} cannot introduce or mix rule ids")
            self._require_evidence(issue.id, issue.evidence_segment_ids, issue.evidence_beat_ids, segment_ids, beat_ids)
            allowed_segment_ids: set[str] = set()
            allowed_beat_ids: set[str] = set()
            for finding in source_findings:
                for statement in (
                    finding.chain.observation,
                    finding.chain.interpretation,
                    finding.chain.risk_hypothesis,
                    finding.chain.action,
                    finding.chain.verification,
                    reviews_by_finding[finding.id].rationale,
                ):
                    allowed_segment_ids.update(statement.evidence_segment_ids)
                    allowed_beat_ids.update(statement.evidence_beat_ids)
            introduced_segments = set(issue.evidence_segment_ids) - allowed_segment_ids
            introduced_beats = set(issue.evidence_beat_ids) - allowed_beat_ids
            if introduced_segments or introduced_beats:
                raise ValueError(
                    f"{issue.id} introduces evidence not present in its source findings or reviews"
                )

            expected_reviewers = {
                reviewer_id
                for finding in source_findings
                for reviewer_id in (
                    finding.expert_id,
                    reviews_by_finding[finding.id].reviewer_id,
                )
            }
            issue_reviewers = {judgment.reviewer_id for judgment in issue.judgments}
            if issue_reviewers != expected_reviewers:
                raise ValueError(f"{issue.id} judgments do not match its source reviewers")
            derived = Disagreement(
                id=f"derived:{issue.id}",
                topic=issue.rule_id,
                judgments=issue.judgments,
                alternative_explanations=issue.alternative_explanations,
            )
            if (
                issue.status != derived.status
                or issue.requires_human_confirmation != derived.requires_human_confirmation
            ):
                raise ValueError(f"{issue.id} disagreement status is inconsistent with judgments")

        if len(self.top_bottleneck_issue_ids) != len(set(self.top_bottleneck_issue_ids)):
            raise ValueError("top bottleneck issue ids must be unique")
        self._require_known("issue", "top bottlenecks", self.top_bottleneck_issue_ids, issue_ids)

        for finding in self.findings:
            chain = finding.chain
            for owner, statement in (
                (f"{finding.id}:observation", chain.observation),
                (f"{finding.id}:interpretation", chain.interpretation),
                (f"{finding.id}:risk", chain.risk_hypothesis),
                (f"{finding.id}:action", chain.action),
                (f"{finding.id}:verification", chain.verification),
            ):
                self._require_evidence(
                    owner,
                    statement.evidence_segment_ids,
                    statement.evidence_beat_ids,
                    segment_ids,
                    beat_ids,
                )
        for review in self.counter_reviews:
            self._require_evidence(
                review.id,
                review.rationale.evidence_segment_ids,
                review.rationale.evidence_beat_ids,
                segment_ids,
                beat_ids,
            )
        return self

    @staticmethod
    def _require_known(label: str, owner: str, references: list[str], known: set[str]) -> None:
        missing = sorted(set(references) - known)
        if missing:
            raise ValueError(f"{owner} references unknown {label} ids: {missing}")

    @classmethod
    def _require_evidence(
        cls,
        owner: str,
        segment_references: list[str],
        beat_references: list[str],
        segment_ids: set[str],
        beat_ids: set[str],
    ) -> None:
        cls._require_known("segment", owner, segment_references, segment_ids)
        cls._require_known("beat", owner, beat_references, beat_ids)
