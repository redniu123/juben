import unittest
from pathlib import Path

from diagnosis.dashboard import (
    DashboardProjector,
    ModelEvaluationRun,
    RegressionSampleRegistry,
    RegressionStatus,
    render_dashboard_html,
)
from diagnosis.evaluation.harness import EvaluationHarness, load_fixture
from diagnosis.mvp import DeterministicDiagnosticMVP
from diagnosis.rewriting import DeterministicRewriteLoop, HumanFeedbackLedger
from diagnosis.rewriting.pipeline import load_request


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "diagnosis"
PHASE3_FIXTURE = FIXTURES / "phase3" / "constrained_rewrite_v0_1.json"
EVALUATION_FIXTURE = FIXTURES / "development" / "minimal_v0_1.json"


class DashboardPhase4Tests(unittest.TestCase):
    def setUp(self):
        self.request = load_request(PHASE3_FIXTURE)
        self.diagnosis = DeterministicDiagnosticMVP().analyze(self.request.source_document)
        self.rewrite = DeterministicRewriteLoop().run(self.request)
        fixture = load_fixture(EVALUATION_FIXTURE)
        self.evaluation = ModelEvaluationRun(
            model_version=self.diagnosis.ruleset_version,
            fixture_version=fixture.fixture_version,
            split=fixture.split,
            frozen=fixture.frozen,
            report=EvaluationHarness().evaluate(fixture.cases),
        )
        self.projector = DashboardProjector()

    def test_viewer_state_timeline_preserves_beat_order_timing_and_changes(self):
        snapshot = self.projector.build(
            document=self.request.source_document,
            diagnosis=self.diagnosis,
            rewrite=self.rewrite,
            evaluation_runs=[self.evaluation],
        )
        timeline = snapshot.viewer_state_timeline
        self.assertEqual([point.beat_id for point in timeline], ["beat-setup-1", "beat-setup-2", "beat-choice"])
        self.assertEqual(timeline[0].timing_range_sec, (0.0, 4.0))
        self.assertEqual(timeline[-1].changed_dimensions, ["knowledge", "choice", "stakes", "prediction"])
        self.assertEqual(timeline[-1].exit_state.open_questions, ["顾家会怎样反击"])

    def test_issue_cards_expose_consensus_disagreement_evidence_and_risk_window(self):
        snapshot = self.projector.build(
            document=self.request.source_document,
            diagnosis=self.diagnosis,
            rewrite=self.rewrite,
            evaluation_runs=[self.evaluation],
        )
        cards = {card.issue_id: card for card in snapshot.issue_cards}
        opening = cards[
            "issue:finding:explicit.opening_without_trackable_task:beat-setup-1:beat-setup-2"
        ]
        unresolved = cards["issue:finding:explicit.open_loop_not_closed_in_document:beat-choice"]
        self.assertEqual(opening.status.value, "consensus")
        self.assertEqual(opening.timing_range_sec, (0.0, 8.0))
        self.assertTrue(opening.evidence_segment_ids)
        self.assertIn("风险", opening.risk_label)
        self.assertEqual(unresolved.status.value, "disagreement")
        self.assertTrue(unresolved.requires_human_confirmation)
        self.assertTrue(unresolved.alternative_explanations)

    def test_evaluation_panel_identifies_version_split_and_experimental_boundary(self):
        snapshot = self.projector.build(
            document=self.request.source_document,
            diagnosis=self.diagnosis,
            rewrite=self.rewrite,
            evaluation_runs=[self.evaluation],
        )
        card = snapshot.evaluation_cards[0]
        self.assertEqual(card.model_version, "0.1-explicit")
        self.assertEqual(card.split, "development")
        self.assertFalse(card.frozen)
        self.assertEqual(card.metrics["segment_type_accuracy"], 1.0)
        self.assertEqual(card.maturity, "experimental")
        self.assertIsNone(snapshot.product_total_score)
        self.assertTrue(any("开发集" in warning for warning in snapshot.warnings))

    def test_feedback_summary_uses_latest_decision_and_preserves_event_count(self):
        candidate_id = self.rewrite.eligible_candidate_ids[0]
        ledger = HumanFeedbackLedger(set(self.rewrite.eligible_candidate_ids))
        first = ledger.record(
            candidate_id=candidate_id,
            decision="accept",
            reason="初看可用",
            actor_id="editor-001",
            expected_revision=0,
        )
        second = ledger.record(
            candidate_id=candidate_id,
            decision="reject",
            reason="复核后发现铺垫损失",
            actor_id="editor-001",
            expected_revision=1,
        )
        snapshot = self.projector.build(
            document=self.request.source_document,
            diagnosis=self.diagnosis,
            rewrite=self.rewrite,
            evaluation_runs=[self.evaluation],
            feedback_entries=[first, second],
        )
        self.assertEqual(snapshot.feedback.total_events, 2)
        self.assertEqual(snapshot.feedback.latest_rejected, 1)
        self.assertEqual(snapshot.feedback.latest_accepted, 0)
        self.assertEqual(snapshot.feedback.latest_by_candidate[candidate_id].id, second.id)

    def test_rejected_feedback_can_be_queued_as_versioned_regression_sample(self):
        candidate_id = self.rewrite.eligible_candidate_ids[0]
        ledger = HumanFeedbackLedger(set(self.rewrite.eligible_candidate_ids))
        feedback = ledger.record(
            candidate_id=candidate_id,
            decision="reject",
            reason="压缩损失了必要的世界观铺垫",
            actor_id="editor-001",
            expected_revision=0,
        )
        registry = RegressionSampleRegistry(
            source_document_checksum=self.rewrite.source_document_checksum,
            eligible_candidate_ids=set(self.rewrite.eligible_candidate_ids),
        )
        sample = registry.queue_from_feedback(
            feedback,
            trigger_issue_ids=self.request.target_issue_ids,
        )
        activated = registry.set_status(
            sample.id,
            status=RegressionStatus.ACTIVE,
            actor_id="review-lead",
            expected_revision=1,
        )
        self.assertEqual(activated.revision, 2)
        self.assertEqual(activated.previous_revision_id, sample.id)
        self.assertEqual(activated.feedback_id, feedback.id)
        self.assertEqual(len(registry.history(sample.sample_key)), 2)

    def test_dashboard_fails_closed_on_mismatched_source_or_unknown_feedback_candidate(self):
        bad_rewrite = self.rewrite.model_copy(update={"source_document_checksum": "0" * 64})
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.projector.build(
                document=self.request.source_document,
                diagnosis=self.diagnosis,
                rewrite=bad_rewrite,
                evaluation_runs=[self.evaluation],
            )

        candidate_id = self.rewrite.eligible_candidate_ids[0]
        ledger = HumanFeedbackLedger({candidate_id})
        feedback = ledger.record(
            candidate_id=candidate_id,
            decision="accept",
            reason="可用",
            actor_id="editor-001",
            expected_revision=0,
        ).model_copy(update={"candidate_id": "candidate:unknown"})
        with self.assertRaisesRegex(ValueError, "feedback"):
            self.projector.build(
                document=self.request.source_document,
                diagnosis=self.diagnosis,
                rewrite=self.rewrite,
                evaluation_runs=[self.evaluation],
                feedback_entries=[feedback],
            )

    def test_dashboard_projection_is_deterministic(self):
        kwargs = dict(
            document=self.request.source_document,
            diagnosis=self.diagnosis,
            rewrite=self.rewrite,
            evaluation_runs=[self.evaluation],
        )
        self.assertEqual(
            self.projector.build(**kwargs).model_dump_json(),
            self.projector.build(**kwargs).model_dump_json(),
        )

    def test_self_contained_html_dashboard_renders_all_phase4_panels(self):
        snapshot = self.projector.build(
            document=self.request.source_document,
            diagnosis=self.diagnosis,
            rewrite=self.rewrite,
            evaluation_runs=[self.evaluation],
        )
        html = render_dashboard_html(snapshot)
        self.assertIn("<!doctype html>", html.lower())
        self.assertIn("Viewer State 时间轴", html)
        self.assertIn("证据、风险与分歧", html)
        self.assertIn("模型版本评测", html)
        self.assertIn("反馈与回归样本", html)
        self.assertIn("experimental", html)
        self.assertNotIn("产品总分", html)

    def test_html_dashboard_escapes_untrusted_script_content(self):
        snapshot = self.projector.build(
            document=self.request.source_document,
            diagnosis=self.diagnosis,
            rewrite=self.rewrite,
            evaluation_runs=[self.evaluation],
        )
        poisoned = snapshot.model_copy(deep=True)
        poisoned.warnings.append("<script>alert('x')</script>")
        html = render_dashboard_html(poisoned)
        self.assertNotIn("<script>alert", html)
        self.assertIn("&lt;script&gt;", html)


if __name__ == "__main__":
    unittest.main()
