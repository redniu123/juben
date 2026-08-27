import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from pydantic import ValidationError

from diagnosis.case_intake import (
    CaseCard,
    CaseIntakeRegistry,
    RulePromotionBlocked,
    default_authorized_roots,
    load_case_card,
)
from diagnosis.case_intake.models import Phase5BDataContract, TemporalEvidence
from diagnosis.case_intake.pipeline import main


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "diagnosis" / "phase5a"
CARDS = FIXTURES / "cards"


class CaseIntakePhase5ATests(unittest.TestCase):
    def setUp(self):
        self.roots = default_authorized_roots()

    def test_two_authorized_e1_case_cards_load_and_verify(self):
        registry = CaseIntakeRegistry.load_directory(CARDS, authorized_roots=self.roots)

        self.assertEqual([card.case_id for card in registry.cards], ["douyin-case-001", "douyin-case-002"])
        self.assertTrue(all(card.evidence_grade.value == "E1" for card in registry.cards))
        self.assertTrue(all(card.verify_content_checksum() for card in registry.cards))
        self.assertTrue(all(card.verify_source_bundle_hash() for card in registry.cards))
        self.assertEqual(registry.external_api_calls, 0)

    def test_schema_is_strict_and_e1_blocks_causal_claims(self):
        payload = json.loads((CARDS / "case_one_v0_1.json").read_text(encoding="utf-8"))
        payload["unexpected"] = "not allowed"
        with self.assertRaises(ValidationError):
            CaseCard.model_validate(payload)

        payload.pop("unexpected")
        payload["reviewer_claims"][0]["claim_level"] = "causal_result"
        with self.assertRaisesRegex(ValidationError, "E5"):
            CaseCard.model_validate(payload)

    def test_sampled_frame_precision_cannot_exceed_sampling_density(self):
        with self.assertRaisesRegex(ValidationError, "sampling interval"):
            TemporalEvidence(
                start_sec=3.0,
                end_sec=3.0,
                basis="sampled_frame",
                sampling_interval_sec=3.0,
                temporal_resolution_sec=0.001,
            )

    def test_frozen_checksum_tampering_is_rejected(self):
        payload = json.loads((CARDS / "case_one_v0_1.json").read_text(encoding="utf-8"))
        payload["summary"] += " tampered"
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "tampered.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "content checksum mismatch"):
                load_case_card(path, authorized_roots=self.roots)

    def test_source_artifact_tampering_is_rejected(self):
        source_root = self.roots["case_one"]
        with tempfile.TemporaryDirectory() as temp_dir:
            copied_root = Path(temp_dir) / "case_one"
            copied_root.mkdir()
            shutil.copy2(source_root / "案例说明.txt", copied_root / "案例说明.txt")
            with (copied_root / "案例说明.txt").open("r+b") as stream:
                first_byte = stream.read(1)
                stream.seek(0)
                stream.write(bytes([first_byte[0] ^ 0x01]))
            with self.assertRaisesRegex(ValueError, "artifact hash mismatch"):
                load_case_card(
                    CARDS / "case_one_v0_1.json",
                    authorized_roots={**self.roots, "case_one": copied_root},
                )

    def test_authorization_scope_rejects_traversal_and_wrong_case_root(self):
        payload = json.loads((CARDS / "case_one_v0_1.json").read_text(encoding="utf-8"))
        payload["artifacts"][0]["relative_path"] = "../案例二/案例说明.txt"
        card = CaseCard.model_validate(payload)
        object.__setattr__(card, "source_bundle_hash", card.computed_source_bundle_hash())
        object.__setattr__(card, "content_checksum", card.computed_content_checksum())
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "escape.json"
            path.write_text(card.model_dump_json(), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "authorized root"):
                load_case_card(path, authorized_roots=self.roots)

    def test_registry_rejects_duplicate_case_and_duplicate_source_bundle(self):
        first = load_case_card(CARDS / "case_one_v0_1.json", authorized_roots=self.roots)
        second = first.model_copy(deep=True)
        with self.assertRaisesRegex(ValueError, "duplicate case_id"):
            CaseIntakeRegistry.from_cards([first, second], external_api_calls=0)

        second.case_id = "douyin-case-duplicate-source"
        object.__setattr__(second, "content_checksum", second.computed_content_checksum())
        with self.assertRaisesRegex(ValueError, "duplicate source bundle"):
            CaseIntakeRegistry.from_cards([first, second], external_api_calls=0)

    def test_case_one_is_format_only_and_case_two_does_not_claim_performance(self):
        registry = CaseIntakeRegistry.load_directory(CARDS, authorized_roots=self.roots)
        by_id = {card.case_id: card for card in registry.cards}

        first = by_id["douyin-case-001"]
        self.assertEqual(first.rule_status.value, "rejected_as_rule")
        self.assertTrue(any("毫秒" in item.statement for item in first.surface_patterns_not_to_copy))
        self.assertIsNone(first.performance_data)

        second = by_id["douyin-case-002"]
        self.assertEqual(second.rule_status.value, "case_only")
        self.assertIsNone(second.performance_data)
        self.assertTrue(any("600万人点赞" in item.statement for item in second.unknowns))
        self.assertTrue(all("600万人点赞" not in item.statement for item in second.observable_strengths))

    def test_transferable_mechanisms_map_to_existing_contracts_without_rule_mutation(self):
        registry = CaseIntakeRegistry.load_directory(CARDS, authorized_roots=self.roots)
        report = registry.build_learning_report()

        self.assertGreaterEqual(len(report.candidates), 4)
        self.assertTrue(all(candidate.status.value in {"hypothesis", "case_only"} for candidate in report.candidates))
        self.assertTrue(all(not candidate.promotion_allowed for candidate in report.candidates))
        self.assertEqual(len(report.regression_queue), len(report.candidates))
        self.assertTrue(all(item.requires_human_confirmation for item in report.regression_queue))
        self.assertTrue(all(item.requires_real_data_calibration for item in report.regression_queue))
        self.assertTrue(any("phase2:evidence_bound_chain" in candidate.target_mappings for candidate in report.candidates))
        self.assertTrue(any("phase4:viewer_state_timeline" in candidate.target_mappings for candidate in report.candidates))
        self.assertIsNone(report.product_total_score)
        self.assertEqual(report.external_api_calls, 0)

    def test_rule_promotion_fails_closed_even_when_called_directly(self):
        registry = CaseIntakeRegistry.load_directory(CARDS, authorized_roots=self.roots)
        candidate = registry.build_learning_report().candidates[0]
        with self.assertRaises(RulePromotionBlocked):
            registry.promote_candidate(candidate.id)

    def test_phase5b_contract_requires_scope_dates_rights_anonymization_and_confounders(self):
        contract = Phase5BDataContract.model_validate_json(
            (FIXTURES / "phase5b_data_contract_v0_1.json").read_text(encoding="utf-8")
        )
        self.assertEqual(contract.status, "definition_only")
        self.assertIsNone(contract.submission)
        self.assertFalse(contract.platform_thresholds_permitted)

        payload = contract.model_dump(mode="python")
        payload["platform_thresholds"] = {"three_second_retention": 0.7}
        with self.assertRaises(ValidationError):
            Phase5BDataContract.model_validate(payload)

    def test_cli_output_is_stable_and_reports_zero_external_calls(self):
        args = [str(CARDS)]
        first_stdout = io.StringIO()
        second_stdout = io.StringIO()
        with redirect_stdout(first_stdout):
            self.assertEqual(main(args, authorized_roots=self.roots), 0)
        with redirect_stdout(second_stdout):
            self.assertEqual(main(args, authorized_roots=self.roots), 0)

        self.assertEqual(first_stdout.getvalue(), second_stdout.getvalue())
        payload = json.loads(first_stdout.getvalue())
        self.assertEqual(payload["case_count"], 2)
        self.assertEqual(payload["external_api_calls"], 0)
        self.assertIsNone(payload["product_total_score"])
        self.assertNotIn("platform_thresholds", payload)


if __name__ == "__main__":
    unittest.main()
