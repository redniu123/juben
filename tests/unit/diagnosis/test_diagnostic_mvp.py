import json
import socket
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from diagnosis.mvp import (
    DeterministicDiagnosticMVP,
    DiagnosticMVPReport,
    ExpertPerspective,
)
from diagnosis.evaluation.offline import OfflineBoundaryViolation
from diagnosis.schemas import DiagnosisDocument


FIXTURE = (
    Path(__file__).parents[2]
    / "fixtures"
    / "diagnosis"
    / "phase2"
    / "explicit_issues_v0_1.json"
)


class DiagnosticMVPTests(unittest.TestCase):
    def setUp(self):
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.document = DiagnosisDocument.model_validate(payload)
        self.report = DeterministicDiagnosticMVP().analyze(self.document)

    def test_all_expert_perspectives_run_in_isolation(self):
        perspectives = {run.perspective for run in self.report.expert_runs}
        self.assertEqual(perspectives, set(ExpertPerspective))
        self.assertEqual(len(self.report.expert_runs), len(ExpertPerspective))
        self.assertTrue(all(run.context_isolation_id for run in self.report.expert_runs))
        self.assertEqual(
            len({run.context_isolation_id for run in self.report.expert_runs}),
            len(self.report.expert_runs),
        )

    def test_findings_preserve_observation_to_verification_chain(self):
        self.assertGreaterEqual(len(self.report.findings), 2)
        for finding in self.report.findings:
            self.assertEqual(finding.chain.observation.claim_level, "observation")
            self.assertEqual(finding.chain.interpretation.claim_level, "interpretation")
            self.assertEqual(finding.chain.risk_hypothesis.claim_level, "risk_hypothesis")
            for claim in (
                finding.chain.observation,
                finding.chain.interpretation,
                finding.chain.risk_hypothesis,
            ):
                self.assertTrue(claim.evidence_segment_ids or claim.evidence_beat_ids)
                self.assertIsNotNone(claim.provenance)
            self.assertTrue(
                finding.chain.action.evidence_segment_ids
                or finding.chain.action.evidence_beat_ids
            )
            self.assertIsNotNone(finding.chain.action.provenance)
            self.assertTrue(
                finding.chain.verification.evidence_segment_ids
                or finding.chain.verification.evidence_beat_ids
            )

    def test_counter_review_records_alternatives_and_disagreement(self):
        self.assertEqual(len(self.report.counter_reviews), len(self.report.findings))
        self.assertTrue(
            all(review.alternative_explanations for review in self.report.counter_reviews)
        )
        statuses = {issue.status for issue in self.report.issues}
        self.assertIn("consensus", statuses)
        self.assertIn("disagreement", statuses)
        self.assertTrue(
            any(issue.requires_human_confirmation for issue in self.report.issues)
        )

    def test_aggregator_only_uses_existing_findings_and_locatable_evidence(self):
        finding_ids = {finding.id for finding in self.report.findings}
        segment_ids = {segment.id for segment in self.document.segments}
        beat_ids = {beat.id for beat in self.document.beats}
        for issue in self.report.issues:
            self.assertTrue(set(issue.finding_ids).issubset(finding_ids))
            self.assertTrue(set(issue.evidence_segment_ids).issubset(segment_ids))
            self.assertTrue(set(issue.evidence_beat_ids).issubset(beat_ids))
        self.assertLessEqual(len(self.report.top_bottleneck_issue_ids), 3)
        self.assertIsNone(self.report.product_total_score)
        self.assertEqual(self.report.external_api_calls, 0)

    def test_report_rejects_an_aggregator_invented_finding_reference(self):
        payload = self.report.model_dump(mode="python")
        payload["issues"][0]["finding_ids"] = ["invented-finding"]
        with self.assertRaisesRegex(ValidationError, "unknown finding"):
            DiagnosticMVPReport.model_validate(payload)

    def test_report_rejects_aggregator_evidence_from_an_unrelated_finding(self):
        payload = self.report.model_dump(mode="python")
        payload["issues"][0]["evidence_segment_ids"] = ["seg-choice"]
        payload["issues"][0]["evidence_beat_ids"] = ["beat-choice"]
        with self.assertRaisesRegex(ValidationError, "introduces evidence"):
            DiagnosticMVPReport.model_validate(payload)

    def test_report_rejects_disagreement_status_inconsistent_with_judgments(self):
        payload = self.report.model_dump(mode="python")
        payload["issues"][0]["status"] = "disagreement"
        payload["issues"][0]["requires_human_confirmation"] = True
        with self.assertRaisesRegex(ValidationError, "status is inconsistent"):
            DiagnosticMVPReport.model_validate(payload)

    def test_reference_run_is_deterministic_for_same_document(self):
        repeated = DeterministicDiagnosticMVP().analyze(self.document)
        self.assertEqual(
            self.report.model_dump(mode="json"),
            repeated.model_dump(mode="json"),
        )

    def test_reference_run_is_deterministic_across_fresh_input_parses(self):
        first = DiagnosisDocument.model_validate_json(FIXTURE.read_text(encoding="utf-8"))
        second = DiagnosisDocument.model_validate_json(FIXTURE.read_text(encoding="utf-8"))

        first_report = DeterministicDiagnosticMVP().analyze(first)
        second_report = DeterministicDiagnosticMVP().analyze(second)

        self.assertEqual(
            first_report.model_dump(mode="json"),
            second_report.model_dump(mode="json"),
        )

    def test_phase2_pipeline_fails_closed_on_network_attempt(self):
        engine = DeterministicDiagnosticMVP()

        def attempt_network(*_args):
            socket.create_connection(("example.invalid", 443))
            return []

        with patch.object(engine, "_run_expert", side_effect=attempt_network):
            with self.assertRaises(OfflineBoundaryViolation) as raised:
                engine.analyze(self.document)
        self.assertEqual(raised.exception.external_call_attempts, 1)


if __name__ == "__main__":
    unittest.main()
