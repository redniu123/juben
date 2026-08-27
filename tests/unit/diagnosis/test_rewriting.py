import json
import socket
import unittest
from pathlib import Path

from pydantic import ValidationError

from diagnosis.evaluation.offline import OfflineBoundaryViolation
from diagnosis.rewriting import (
    ConstraintBundle,
    DeterministicRewriteLoop,
    FeedbackConflict,
    FeedbackDecision,
    HumanFeedbackLedger,
    RewriteMode,
    RewriteRequest,
)
from diagnosis.schemas import DiagnosisDocument


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "diagnosis"
PHASE2_FIXTURE = FIXTURES / "phase2" / "explicit_issues_v0_1.json"
PHASE3_FIXTURE = FIXTURES / "phase3" / "constrained_rewrite_v0_1.json"


def load_request() -> RewriteRequest:
    envelope = json.loads(PHASE3_FIXTURE.read_text(encoding="utf-8"))
    document = DiagnosisDocument.model_validate_json(PHASE2_FIXTURE.read_text(encoding="utf-8"))
    return RewriteRequest(
        source_document=document,
        target_issue_ids=envelope["target_issue_ids"],
        constraints=ConstraintBundle.model_validate(envelope["constraints"]),
    )


class ConstrainedRewriteLoopTests(unittest.TestCase):
    def setUp(self):
        self.request = load_request()
        self.loop = DeterministicRewriteLoop()

    def test_locks_must_be_explicitly_human_confirmed(self):
        payload = self.request.constraints.model_dump(mode="json")
        payload["confirmation"]["confirmed"] = False
        with self.assertRaisesRegex(ValidationError, "must be confirmed"):
            ConstraintBundle.model_validate(payload)

        payload = self.request.constraints.model_dump(mode="json")
        payload["confirmation"]["actor_id"] = "different-editor"
        with self.assertRaisesRegex(ValidationError, "actor"):
            ConstraintBundle.model_validate(payload)

    def test_generates_conservative_balanced_high_stimulus_and_keep_original(self):
        report = self.loop.run(self.request)
        self.assertEqual(
            {candidate.mode for candidate in report.candidates},
            {
                RewriteMode.CONSERVATIVE,
                RewriteMode.BALANCED,
                RewriteMode.HIGH_STIMULUS,
                RewriteMode.KEEP_ORIGINAL,
            },
        )
        self.assertTrue(all(candidate.operations for candidate in report.candidates))

    def test_new_facts_are_marked_with_provenance(self):
        report = self.loop.run(self.request)
        added = [fact for candidate in report.candidates for fact in candidate.facts if fact.origin == "ai_added"]
        self.assertTrue(added)
        for fact in added:
            self.assertEqual(fact.provenance.source_type.value, "derived")
            self.assertEqual(fact.provenance.method, "deterministic_phase3_candidate_generation")
            self.assertTrue(fact.provenance.parent_revision_ids)

    def test_constraint_and_continuity_violations_fail_closed(self):
        report = self.loop.run(self.request)
        high = next(candidate for candidate in report.candidates if candidate.mode == RewriteMode.HIGH_STIMULUS)
        self.assertFalse(high.constraint_review.eligible)
        codes = {violation.code for violation in high.constraint_review.violations}
        self.assertIn("style.stimulus_limit", codes)
        self.assertIn("canon.unlocked_character", codes)
        self.assertIn("continuity.knowledge_before_established", codes)
        self.assertNotIn(high.id, report.eligible_candidate_ids)

    def test_only_eligible_candidates_enter_blind_comparison(self):
        report = self.loop.run(self.request)
        compared = {
            candidate_id
            for comparison in report.comparisons
            for candidate_id in comparison.candidate_ids
        }
        self.assertEqual(compared, set(report.eligible_candidate_ids))
        rejected = {candidate.id for candidate in report.candidates if not candidate.constraint_review.eligible}
        self.assertTrue(rejected.isdisjoint(compared))

    def test_pairwise_comparison_is_anonymous_swapped_and_dimension_specific(self):
        report = self.loop.run(self.request)
        self.assertTrue(report.comparisons)
        for comparison in report.comparisons:
            first, second = comparison.passes
            self.assertEqual(first.presentation["A"], second.presentation["B"])
            self.assertEqual(first.presentation["B"], second.presentation["A"])
            self.assertNotIn("original", first.presentation)
            self.assertEqual(first.dimension, second.dimension)
            self.assertIn(first.dimension, report.comparison_dimensions)
            self.assertEqual(first.preferred_candidate_id, second.preferred_candidate_id)
            self.assertTrue(comparison.position_consistent)

    def test_generator_and_comparator_contexts_are_isolated_and_no_total_score_exists(self):
        report = self.loop.run(self.request)
        generator_contexts = {candidate.generation_context_id for candidate in report.candidates}
        comparator_contexts = {
            comparison.comparison_context_id
            for comparison in report.comparisons
        }
        self.assertTrue(generator_contexts.isdisjoint(comparator_contexts))
        self.assertIsNone(report.product_total_score)
        self.assertEqual(report.external_api_calls, 0)

    def test_report_is_deterministic_across_fresh_parses(self):
        first = self.loop.run(load_request()).model_dump_json()
        second = self.loop.run(load_request()).model_dump_json()
        self.assertEqual(first, second)

    def test_phase3_pipeline_fails_closed_on_network_attempt(self):
        original = self.loop._generate_candidates

        def attempting_network(request):
            socket.create_connection(("example.com", 80), timeout=0.01)
            return original(request)

        self.loop._generate_candidates = attempting_network
        with self.assertRaises(OfflineBoundaryViolation):
            self.loop.run(self.request)


class HumanFeedbackLedgerTests(unittest.TestCase):
    def setUp(self):
        self.report = DeterministicRewriteLoop().run(load_request())
        self.candidate_id = self.report.eligible_candidate_ids[0]
        self.ledger = HumanFeedbackLedger(set(self.report.eligible_candidate_ids))

    def test_accept_or_reject_records_human_reason_and_revision(self):
        accepted = self.ledger.record(
            candidate_id=self.candidate_id,
            decision=FeedbackDecision.ACCEPT,
            reason="保留正典且开场任务更清楚",
            actor_id="editor-001",
            expected_revision=0,
        )
        rejected = self.ledger.record(
            candidate_id=self.candidate_id,
            decision=FeedbackDecision.REJECT,
            reason="仍需保留第二句世界观信息",
            actor_id="editor-001",
            expected_revision=1,
        )
        self.assertEqual([entry.revision for entry in self.ledger.history(self.candidate_id)], [1, 2])
        self.assertEqual(rejected.previous_feedback_id, accepted.id)
        self.assertEqual(rejected.provenance.source_type.value, "human_correction")

    def test_feedback_rejects_unknown_candidate_and_stale_revision(self):
        with self.assertRaises(KeyError):
            self.ledger.record(
                candidate_id="candidate:unknown",
                decision="reject",
                reason="不存在",
                actor_id="editor-001",
                expected_revision=0,
            )
        self.ledger.record(
            candidate_id=self.candidate_id,
            decision="accept",
            reason="可采用",
            actor_id="editor-001",
            expected_revision=0,
        )
        with self.assertRaises(FeedbackConflict):
            self.ledger.record(
                candidate_id=self.candidate_id,
                decision="reject",
                reason="并发旧版本",
                actor_id="editor-002",
                expected_revision=0,
            )


if __name__ == "__main__":
    unittest.main()
