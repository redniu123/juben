"""Pure Phase 4 projection from validated domain reports to dashboard JSON."""

from __future__ import annotations

from datetime import datetime, timezone

from diagnosis.dashboard.models import (
    DashboardSnapshot,
    EvaluationCard,
    FeedbackPanel,
    IssueCard,
    ModelEvaluationRun,
    RegressionSampleRevision,
    ViewerStatePoint,
)
from diagnosis.mvp.models import DiagnosticMVPReport
from diagnosis.rewriting.models import FeedbackDecision, FeedbackEntry, RewriteReport
from diagnosis.rewriting.pipeline import source_document_checksum
from diagnosis.schemas import DiagnosisDocument, Provenance, ProvenanceSource


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class DashboardProjector:
    """Build a deterministic dashboard read model without product-facing scores."""

    def build(
        self,
        *,
        document: DiagnosisDocument,
        diagnosis: DiagnosticMVPReport,
        rewrite: RewriteReport,
        evaluation_runs: list[ModelEvaluationRun],
        feedback_entries: list[FeedbackEntry] | None = None,
        regression_samples: list[RegressionSampleRevision] | None = None,
    ) -> DashboardSnapshot:
        checksum = source_document_checksum(document)
        if rewrite.source_document_checksum != checksum:
            raise ValueError("rewrite report source checksum does not match dashboard document")
        if source_document_checksum(diagnosis.source_document) != checksum:
            raise ValueError("diagnosis report source document does not match dashboard document")

        timeline = [
            ViewerStatePoint(
                beat_id=beat.id,
                order=beat.order,
                summary=beat.summary,
                timing_range_sec=beat.timing_range_sec,
                timing_confidence=beat.timing_confidence,
                changed_dimensions=[dimension.value for dimension in beat.changed_dimensions],
                entry_state=beat.entry_state,
                exit_state=beat.exit_state,
            )
            for beat in sorted(document.beats, key=lambda item: item.order)
        ]
        beats = {beat.id: beat for beat in document.beats}
        findings = {finding.id: finding for finding in diagnosis.findings}
        issue_cards: list[IssueCard] = []
        for issue in diagnosis.issues:
            linked = [findings[finding_id] for finding_id in issue.finding_ids]
            risk = linked[0].chain.risk_hypothesis.statement
            timed = [beats[beat_id] for beat_id in issue.evidence_beat_ids if beats[beat_id].timing is not None]
            timing_range = None
            if timed:
                timing_range = (
                    min(beat.timing.start_sec for beat in timed),
                    max(beat.timing.end_sec for beat in timed),
                )
            issue_cards.append(
                IssueCard(
                    issue_id=issue.id,
                    rule_id=issue.rule_id,
                    status=issue.status,
                    requires_human_confirmation=issue.requires_human_confirmation,
                    confidence=issue.confidence.level,
                    evidence_segment_ids=issue.evidence_segment_ids,
                    evidence_beat_ids=issue.evidence_beat_ids,
                    timing_range_sec=timing_range,
                    risk_label="结构风险（未校准）",
                    risk_hypothesis=risk,
                    alternative_explanations=issue.alternative_explanations,
                )
            )

        evaluation_cards = [self._evaluation_card(run) for run in evaluation_runs]
        feedback = self._feedback_panel(feedback_entries or [], rewrite)
        current_regressions = list(regression_samples or [])
        for sample in current_regressions:
            if sample.source_document_checksum != checksum:
                raise ValueError(f"regression sample {sample.id} has a mismatched source checksum")

        warnings: list[str] = []
        if not evaluation_cards:
            warnings.append("尚无模型版本评测；所有诊断与比较能力保持实验标记。")
        for card in evaluation_cards:
            if card.split == "development" or not card.frozen:
                warnings.append(
                    f"模型 {card.model_version} 当前仅有未冻结开发集结果，不可解释为上线效果。"
                )
        if not feedback.latest_by_candidate:
            warnings.append("尚无人工候选反馈，接受率与回归样本覆盖度不可计算。")

        external_calls = sum(card.external_api_calls for card in evaluation_cards)
        return DashboardSnapshot(
            source_document_checksum=checksum,
            viewer_state_timeline=timeline,
            issue_cards=issue_cards,
            evaluation_cards=evaluation_cards,
            feedback=feedback,
            regression_samples=current_regressions,
            candidate_count=len(rewrite.candidates),
            eligible_candidate_count=len(rewrite.eligible_candidate_ids),
            warnings=warnings,
            product_total_score=None,
            external_api_calls=external_calls,
            provenance=Provenance(
                id=f"prov:dashboard:{checksum[:16]}",
                source_type=ProvenanceSource.DERIVED,
                source_id=checksum,
                method="phase4_dashboard_projection",
                parent_revision_ids=[diagnosis.provenance.id, rewrite.provenance.id],
                created_at=_EPOCH,
                metadata={"phase": "phase4"},
            ),
        )

    @staticmethod
    def _evaluation_card(run: ModelEvaluationRun) -> EvaluationCard:
        report = run.report
        return EvaluationCard(
            model_version=run.model_version,
            fixture_version=run.fixture_version,
            split=run.split,
            frozen=run.frozen,
            case_count=report.case_count,
            metrics={
                "segment_type_accuracy": report.segment_type_accuracy,
                "mean_beat_timing_iou": report.mean_beat_timing_iou,
                "evidence_reference_integrity": report.evidence_reference_integrity,
                "annotator_disagreement_rate": report.annotator_disagreement_rate,
                "categorical_cohen_kappa": report.categorical_cohen_kappa,
            },
            invalid_evidence_references=report.invalid_evidence_references,
            maturity="experimental",
            external_api_calls=report.external_api_calls,
        )

    @staticmethod
    def _feedback_panel(entries: list[FeedbackEntry], rewrite: RewriteReport) -> FeedbackPanel:
        eligible = set(rewrite.eligible_candidate_ids)
        latest: dict[str, FeedbackEntry] = {}
        for entry in entries:
            if entry.candidate_id not in eligible:
                raise ValueError(f"feedback {entry.id} references unknown or ineligible candidate")
            current = latest.get(entry.candidate_id)
            if current is not None and entry.revision <= current.revision:
                raise ValueError(f"feedback revisions for {entry.candidate_id} are not strictly increasing")
            latest[entry.candidate_id] = entry
        accepted = sum(entry.decision == FeedbackDecision.ACCEPT for entry in latest.values())
        rejected = sum(entry.decision == FeedbackDecision.REJECT for entry in latest.values())
        return FeedbackPanel(
            total_events=len(entries),
            latest_accepted=accepted,
            latest_rejected=rejected,
            latest_by_candidate=latest,
        )
