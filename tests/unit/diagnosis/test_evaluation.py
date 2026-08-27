import importlib
import socket
import sys
from types import ModuleType
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from diagnosis.evaluation import EvaluationHarness, load_fixture
from diagnosis.evaluation.models import EvaluationCase
from diagnosis.evaluation.offline import OfflineBoundary, OfflineBoundaryViolation


FIXTURES = Path(__file__).parents[2] / "fixtures" / "diagnosis"


class OfflineEvaluationHarnessTests(unittest.TestCase):
    def test_replay_fixture_runs_without_external_provider(self):
        fixture = load_fixture(FIXTURES / "development" / "minimal_v0_1.json")
        report = EvaluationHarness().evaluate(fixture.cases)

        self.assertEqual(report.case_count, 1)
        self.assertEqual(report.segment_type_accuracy, 1.0)
        self.assertEqual(report.mean_beat_timing_iou, 1.0)
        self.assertEqual(report.evidence_reference_integrity, 1.0)
        self.assertAlmostEqual(report.categorical_cohen_kappa, 1 / 3)
        self.assertEqual(report.external_api_calls, 0)

    def test_invalid_evidence_reference_is_counted_not_hidden(self):
        fixture = load_fixture(FIXTURES / "development" / "minimal_v0_1.json")
        fixture.cases[0].prediction.claims[0].evidence_segment_ids = ["missing-segment"]

        report = EvaluationHarness().evaluate(fixture.cases)

        self.assertEqual(report.evidence_reference_integrity, 0.5)
        self.assertEqual(report.invalid_evidence_references, ["case-001:missing-segment"])

    def test_blind_fixture_is_frozen_and_checksum_verified(self):
        fixture = load_fixture(FIXTURES / "blind" / "frozen_v0_1.json")

        self.assertEqual(fixture.split, "blind")
        self.assertTrue(fixture.frozen)
        self.assertTrue(fixture.verify_content_checksum())

    def test_exactly_two_expert_annotators_are_required(self):
        fixture = load_fixture(FIXTURES / "development" / "minimal_v0_1.json")
        payload = fixture.cases[0].model_dump(mode="python")
        third = dict(payload["expert_annotations"][0])
        third["annotator_id"] = "expert-c"
        payload["expert_annotations"].append(third)

        with self.assertRaises(ValidationError):
            EvaluationCase.model_validate(payload)

        # Defend at runtime too: in-place list mutation bypasses assignment validation.
        fixture.cases[0].expert_annotations.append(
            fixture.cases[0].expert_annotations[0].model_copy(
                update={"annotator_id": "expert-c"},
                deep=True,
            )
        )
        with self.assertRaisesRegex(ValueError, "exactly two"):
            EvaluationHarness().evaluate(fixture.cases)

    def test_harness_blocks_and_counts_network_attempts(self):
        fixture = load_fixture(FIXTURES / "development" / "minimal_v0_1.json")

        def attempt_network(*_args):
            socket.create_connection(("example.invalid", 443))
            return 1.0

        with patch("diagnosis.evaluation.harness.interval_iou", side_effect=attempt_network):
            with self.assertRaises(OfflineBoundaryViolation) as raised:
                EvaluationHarness().evaluate(fixture.cases)

        self.assertEqual(raised.exception.external_call_attempts, 1)

    def test_offline_boundary_blocks_provider_imports(self):
        with OfflineBoundary(blocked_provider_roots={"diagnosis_test_provider"}) as boundary:
            with self.assertRaises(OfflineBoundaryViolation):
                importlib.import_module("diagnosis_test_provider.sdk")

        self.assertEqual(boundary.provider_import_attempts, 1)
        self.assertEqual(boundary.external_call_attempts, 1)

    def test_offline_boundary_blocks_already_cached_provider_imports(self):
        provider_name = "diagnosis_cached_test_provider"
        cached_provider = ModuleType(provider_name)
        sys.modules[provider_name] = cached_provider
        try:
            with OfflineBoundary(blocked_provider_roots={provider_name}) as boundary:
                with self.assertRaises(OfflineBoundaryViolation):
                    importlib.import_module(provider_name)
            self.assertEqual(boundary.provider_import_attempts, 1)
            self.assertEqual(boundary.external_call_attempts, 1)
        finally:
            sys.modules.pop(provider_name, None)

    def test_offline_boundary_blocks_sends_on_an_existing_socket(self):
        existing_socket = socket.socket()
        try:
            with OfflineBoundary() as boundary:
                with self.assertRaises(OfflineBoundaryViolation):
                    existing_socket.send(b"external payload")
            self.assertEqual(boundary.network_attempts, 1)
        finally:
            existing_socket.close()


if __name__ == "__main__":
    unittest.main()
