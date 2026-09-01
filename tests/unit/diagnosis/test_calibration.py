import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from diagnosis.calibration import (
    CalibrationRepository,
    Phase5BCalibrator,
    Phase5BTrial,
    TrialConflict,
    load_trial,
)
from diagnosis.calibration.pipeline import main
from diagnosis.calibration.html import render_calibration_html
from diagnosis.calibration.prepare import finalize_trial_payload


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


METRIC_EXPORT_BYTES = (
    "observation_id,metric_id,value,sample_size,numerator,denominator\n"
    "obs-baseline,early_retention_5s,0.4,100,40,100\n"
    "obs-baseline,average_watch_duration_sec,12.0,100,,\n"
    "obs-candidate,early_retention_5s,0.5,100,50,100\n"
    "obs-candidate,average_watch_duration_sec,14.0,100,,\n"
    "obs-ordinary-control,early_retention_5s,0.45,100,45,100\n"
    "obs-ordinary-control,average_watch_duration_sec,13.0,100,,\n"
    "obs-failure-control,early_retention_5s,0.2,100,20,100\n"
    "obs-failure-control,average_watch_duration_sec,8.0,100,,\n"
).encode("utf-8")


def _base_payload(*, dataset_kind: str = "synthetic_contract_fixture") -> dict:
    artifact_bytes = METRIC_EXPORT_BYTES
    artifact_sha = _sha256_bytes(artifact_bytes)
    payload = {
        "schema_version": "5B.2",
        "status": "frozen_submission",
        "trial_id": "trial-phase5b-reference-001",
        "dataset_kind": dataset_kind,
        "created_at": "2026-09-01T09:00:00+08:00",
        "authorization": {
            "authorization_reference": "authorization:internal-phase5b-reference",
            "authorized_purposes": ["offline_calibration", "internal_trial_report"],
            "granted_at": "2026-09-01T08:00:00+08:00",
            "use_authorized": True,
            "external_network_allowed": False,
            "external_upload_allowed": False,
            "public_redistribution_allowed": False,
        },
        "anonymization": {
            "status": "applied",
            "direct_identifiers_removed": True,
            "pseudonymous_ids_used": True,
            "notes": "Fixture contains generated identifiers only.",
        },
        "metric_definitions": [
            {
                "metric_id": "early_retention_5s",
                "name": "5 秒观察窗留存",
                "kind": "rate",
                "unit": "ratio",
                "direction": "higher_is_better",
                "operational_definition": "预先声明的 5 秒时点仍有效播放的次数占有效起播次数。",
                "numerator_definition": "5 秒时仍有效播放次数",
                "denominator_definition": "有效起播次数",
                "observation_window": "发布后 7 个完整自然日",
                "invalidation_conditions": ["平台口径变化", "观察窗不完整"],
                "confounders": ["流量来源", "发布时间", "视频时长"],
                "forbidden_inferences": ["不能从单次对比推出平台固定阈值"],
            },
            {
                "metric_id": "average_watch_duration_sec",
                "name": "平均观看时长",
                "kind": "mean",
                "unit": "seconds",
                "direction": "higher_is_better",
                "operational_definition": "总观看秒数除以有效播放次数。",
                "numerator_definition": "总观看秒数",
                "denominator_definition": "有效播放次数",
                "observation_window": "发布后 7 个完整自然日",
                "invalidation_conditions": ["统计周期不完整"],
                "confounders": ["视频时长", "重复播放"],
                "forbidden_inferences": ["不能把重看自动解释为喜爱"],
            },
        ],
        "observations": [
            {
                "observation_id": "obs-baseline",
                "case_id": "case-pair-001",
                "anonymous_account_id": "acct_1111111111111111",
                "anonymous_content_id": "content_1111111111111111",
                "variant_id": "script-v1",
                "role": "baseline",
                "published_at": "2026-08-01T12:00:00+08:00",
                "observed_from": "2026-08-01",
                "observed_to": "2026-08-08",
                "as_of_date": "2026-08-09",
                "content_type": "narrative_short_video",
                "genre": "public_good_story",
                "duration_sec": 60.0,
                "traffic_source": "organic_recommendation",
                "paid_traffic": False,
                "metric_values": [
                    {"metric_id": "early_retention_5s", "value": 0.4, "sample_size": 100, "numerator": 40, "denominator": 100, "source_artifact_id": "artifact-export", "source_row": 2},
                    {"metric_id": "average_watch_duration_sec", "value": 12.0, "sample_size": 100, "source_artifact_id": "artifact-export", "source_row": 3},
                ],
                "known_confounders": ["发布时间不同"],
                "source_artifact_ids": ["artifact-export"],
            },
            {
                "observation_id": "obs-candidate",
                "case_id": "case-pair-001",
                "anonymous_account_id": "acct_1111111111111111",
                "anonymous_content_id": "content_2222222222222222",
                "variant_id": "script-v2",
                "role": "candidate",
                "published_at": "2026-08-02T12:00:00+08:00",
                "observed_from": "2026-08-02",
                "observed_to": "2026-08-09",
                "as_of_date": "2026-08-10",
                "content_type": "narrative_short_video",
                "genre": "public_good_story",
                "duration_sec": 62.0,
                "traffic_source": "organic_recommendation",
                "paid_traffic": False,
                "metric_values": [
                    {"metric_id": "early_retention_5s", "value": 0.5, "sample_size": 100, "numerator": 50, "denominator": 100, "source_artifact_id": "artifact-export", "source_row": 4},
                    {"metric_id": "average_watch_duration_sec", "value": 14.0, "sample_size": 100, "source_artifact_id": "artifact-export", "source_row": 5},
                ],
                "known_confounders": ["发布时间不同"],
                "source_artifact_ids": ["artifact-export"],
            },
            {
                "observation_id": "obs-ordinary-control",
                "case_id": "case-control-ordinary",
                "anonymous_account_id": "acct_1111111111111111",
                "anonymous_content_id": "content_3333333333333333",
                "variant_id": "ordinary-control-v1",
                "role": "ordinary_control",
                "published_at": "2026-07-20T12:00:00+08:00",
                "observed_from": "2026-07-20",
                "observed_to": "2026-07-27",
                "as_of_date": "2026-07-28",
                "content_type": "narrative_short_video",
                "genre": "public_good_story",
                "duration_sec": 61.0,
                "traffic_source": "organic_recommendation",
                "paid_traffic": False,
                "metric_values": [
                    {"metric_id": "early_retention_5s", "value": 0.45, "sample_size": 100, "numerator": 45, "denominator": 100, "source_artifact_id": "artifact-export", "source_row": 6},
                    {"metric_id": "average_watch_duration_sec", "value": 13.0, "sample_size": 100, "source_artifact_id": "artifact-export", "source_row": 7},
                ],
                "known_confounders": ["非同期发布"],
                "source_artifact_ids": ["artifact-export"],
            },
            {
                "observation_id": "obs-failure-control",
                "case_id": "case-control-failure",
                "anonymous_account_id": "acct_1111111111111111",
                "anonymous_content_id": "content_4444444444444444",
                "variant_id": "failure-control-v1",
                "role": "failure_control",
                "published_at": "2026-07-10T12:00:00+08:00",
                "observed_from": "2026-07-10",
                "observed_to": "2026-07-17",
                "as_of_date": "2026-07-18",
                "content_type": "narrative_short_video",
                "genre": "public_good_story",
                "duration_sec": 59.0,
                "traffic_source": "organic_recommendation",
                "paid_traffic": False,
                "metric_values": [
                    {"metric_id": "early_retention_5s", "value": 0.2, "sample_size": 100, "numerator": 20, "denominator": 100, "source_artifact_id": "artifact-export", "source_row": 8},
                    {"metric_id": "average_watch_duration_sec", "value": 8.0, "sample_size": 100, "source_artifact_id": "artifact-export", "source_row": 9},
                ],
                "known_confounders": ["非同期发布"],
                "source_artifact_ids": ["artifact-export"],
            },
        ],
        "comparisons": [
            {
                "comparison_id": "comparison-v1-v2",
                "baseline_observation_id": "obs-baseline",
                "candidate_observation_id": "obs-candidate",
                "design": "matched_version",
                "declared_before_analysis": True,
                "matching_dimensions": [
                    "anonymous_account_id",
                    "content_type",
                    "genre",
                    "duration",
                    "traffic_source",
                    "paid_traffic",
                ],
                "max_publication_gap_days": 7,
                "metric_ids": ["early_retention_5s", "average_watch_duration_sec"],
                "unresolved_confounders": ["发布时间不同"],
            }
        ],
        "human_review": {
            "status": "pending",
            "reviewer_id": None,
            "reviewed_at": None,
            "notes": [],
        },
        "source_artifacts": [
            {
                "artifact_id": "artifact-export",
                "relative_path": "anonymous_export.csv",
                "kind": "metric_export_csv",
                "byte_size": len(artifact_bytes),
                "sha256": artifact_sha,
            }
        ],
        "source_bundle_hash": "0" * 64,
        "content_checksum": "0" * 64,
        "platform_thresholds_permitted": False,
        "automatic_rule_promotion_permitted": False,
    }
    trial = Phase5BTrial.model_validate(payload)
    payload["source_bundle_hash"] = trial.computed_source_bundle_hash()
    trial = Phase5BTrial.model_validate(payload)
    payload["content_checksum"] = trial.computed_content_checksum()
    return payload


class Phase5BContractTests(unittest.TestCase):
    def test_contract_is_strict_and_requires_safe_authorization(self):
        payload = _base_payload()
        payload["platform_thresholds"] = {"early_retention_5s": 0.7}
        with self.assertRaises(ValidationError):
            Phase5BTrial.model_validate(payload)

        payload = _base_payload(dataset_kind="authorized_real_outcomes")
        payload["anonymization"]["status"] = "not_assessed"
        with self.assertRaisesRegex(ValidationError, "anonymization"):
            Phase5BTrial.model_validate(payload)

        payload = _base_payload()
        payload["authorization"]["external_upload_allowed"] = True
        with self.assertRaises(ValidationError):
            Phase5BTrial.model_validate(payload)

    def test_rate_metric_reconciles_value_numerator_and_denominator(self):
        payload = _base_payload()
        payload["observations"][0]["metric_values"][0]["value"] = 0.9
        with self.assertRaisesRegex(ValidationError, "numerator/denominator"):
            Phase5BTrial.model_validate(payload)

    def test_comparison_references_and_roles_fail_closed(self):
        payload = _base_payload()
        payload["comparisons"][0]["candidate_observation_id"] = "missing"
        with self.assertRaisesRegex(ValidationError, "unknown observation"):
            Phase5BTrial.model_validate(payload)

        payload = _base_payload()
        payload["observations"][1]["role"] = "baseline"
        with self.assertRaisesRegex(ValidationError, "candidate role"):
            Phase5BTrial.model_validate(payload)

    def test_known_confounders_cannot_be_omitted_from_comparison_plan(self):
        payload = _base_payload()
        payload["comparisons"][0]["unresolved_confounders"] = []
        with self.assertRaisesRegex(ValidationError, "known confounders"):
            Phase5BTrial.model_validate(payload)

    def test_frozen_manifest_and_source_artifact_are_verified(self):
        payload = _base_payload()
        artifact_bytes = METRIC_EXPORT_BYTES
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "anonymous_export.csv").write_bytes(artifact_bytes)
            manifest = root / "trial.json"
            manifest.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            trial = load_trial(manifest, source_root=root)
            self.assertTrue(trial.verify_content_checksum())
            self.assertTrue(trial.verify_source_bundle_hash())

            (root / "anonymous_export.csv").write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "artifact (size|hash) mismatch"):
                load_trial(manifest, source_root=root)

    def test_draft_manifest_is_finalized_from_local_artifact_bytes(self):
        payload = _base_payload()
        payload["status"] = "draft_submission"
        payload.pop("source_bundle_hash")
        payload.pop("content_checksum")
        for artifact in payload["source_artifacts"]:
            artifact.pop("byte_size")
            artifact.pop("sha256")
        artifact_bytes = METRIC_EXPORT_BYTES
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "anonymous_export.csv").write_bytes(artifact_bytes)
            frozen = finalize_trial_payload(payload, source_root=root)
            self.assertEqual(frozen.status, "frozen_submission")
            self.assertTrue(frozen.verify_source_bundle_hash())
            self.assertTrue(frozen.verify_content_checksum())
            self.assertEqual(frozen.source_artifacts[0].byte_size, len(artifact_bytes))
            self.assertEqual(frozen.source_artifacts[0].sha256, _sha256_bytes(artifact_bytes))

    def test_metric_values_must_match_their_declared_csv_rows(self):
        payload = _base_payload()
        payload["status"] = "draft_submission"
        payload.pop("source_bundle_hash")
        payload.pop("content_checksum")
        for artifact in payload["source_artifacts"]:
            artifact.pop("byte_size")
            artifact.pop("sha256")
        tampered = METRIC_EXPORT_BYTES.replace(
            b"obs-baseline,early_retention_5s,0.4,100,40,100",
            b"obs-baseline,early_retention_5s,0.9,100,90,100",
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "anonymous_export.csv").write_bytes(tampered)
            with self.assertRaisesRegex(ValueError, "metric provenance mismatch"):
                finalize_trial_payload(payload, source_root=root)


class Phase5BCalibrationTests(unittest.TestCase):
    def test_synthetic_fixture_never_becomes_real_calibration(self):
        trial = Phase5BTrial.model_validate(_base_payload())
        report = Phase5BCalibrator(trial).build_report()

        self.assertEqual(report.status.value, "contract_validation_only")
        self.assertEqual(report.external_api_calls, 0)
        self.assertIsNone(report.product_total_score)
        self.assertFalse(report.automatic_rule_promotion_allowed)
        self.assertEqual(report.platform_thresholds, [])
        self.assertEqual(report.genre_profile_updates, [])
        self.assertIn("synthetic", " ".join(report.blockers).lower())

        result = report.comparisons[0].metric_results[0]
        self.assertAlmostEqual(result.absolute_delta, 0.1)
        self.assertAlmostEqual(result.relative_delta, 0.25)
        self.assertEqual(result.inference_level.value, "descriptive_only")

    def test_scope_mismatch_blocks_interpretation(self):
        payload = _base_payload(dataset_kind="authorized_real_outcomes")
        payload["observations"][1]["traffic_source"] = "paid_boost"
        trial = Phase5BTrial.model_validate(payload)
        report = Phase5BCalibrator(trial).build_report()

        comparison = report.comparisons[0]
        self.assertEqual(comparison.comparability.value, "blocked")
        self.assertTrue(any("traffic_source" in blocker for blocker in comparison.blockers))
        self.assertTrue(all(item.interpretation.value == "not_interpretable" for item in comparison.metric_results))

    def test_real_outcomes_expose_gates_without_automatic_claims(self):
        payload = _base_payload(dataset_kind="authorized_real_outcomes")
        trial = Phase5BTrial.model_validate(payload)
        report = Phase5BCalibrator(trial).build_report()

        self.assertEqual(report.status.value, "descriptive_only")
        self.assertTrue(report.gates.authorized_real_data)
        self.assertTrue(report.gates.anonymized)
        self.assertTrue(report.gates.ordinary_control_present)
        self.assertTrue(report.gates.failure_control_present)
        self.assertFalse(report.gates.human_confirmation)
        self.assertFalse(report.automatic_rule_promotion_allowed)
        self.assertTrue(any("human" in blocker.lower() or "人工" in blocker for blocker in report.blockers))

    def test_randomized_design_can_record_evidenced_confounder_resolution(self):
        payload = _base_payload(dataset_kind="authorized_real_outcomes")
        comparison = payload["comparisons"][0]
        comparison["design"] = "randomized_ab"
        comparison["randomization_reference"] = "randomization-log:trial-001"
        comparison["unresolved_confounders"] = []
        comparison["resolved_confounders"] = [
            {
                "confounder": "发布时间不同",
                "method": "预先随机分配并按同一观察窗分析",
                "evidence_reference": "randomization-log:trial-001",
            }
        ]
        trial = Phase5BTrial.model_validate(payload)
        report = Phase5BCalibrator(trial).build_report()

        comparison_report = report.comparisons[0]
        self.assertEqual(comparison_report.comparability.value, "comparable")
        self.assertTrue(
            all(
                item.inference_level.value == "controlled_association"
                for item in comparison_report.metric_results
            )
        )

    def test_cli_output_is_stable_offline_and_contains_no_raw_manifest(self):
        payload = _base_payload()
        artifact_bytes = METRIC_EXPORT_BYTES
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "anonymous_export.csv").write_bytes(artifact_bytes)
            manifest = root / "trial.json"
            manifest.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            args = [str(manifest), "--source-root", str(root)]
            first = io.StringIO()
            second = io.StringIO()
            with redirect_stdout(first):
                self.assertEqual(main(args), 0)
            with redirect_stdout(second):
                self.assertEqual(main(args), 0)

            self.assertEqual(first.getvalue(), second.getvalue())
            output = json.loads(first.getvalue())
            self.assertEqual(output["external_api_calls"], 0)
            self.assertEqual(output["status"], "contract_validation_only")
            self.assertNotIn("anonymous_account_id", first.getvalue())
            self.assertNotIn('"source_artifacts":', first.getvalue())

    def test_html_report_escapes_untrusted_caveats_and_contains_no_identifiers(self):
        payload = _base_payload()
        payload["comparisons"][0]["unresolved_confounders"] = [
            "发布时间不同",
            "<script>alert('x')</script>",
        ]
        payload["observations"][0]["known_confounders"].append("<script>alert('x')</script>")
        payload["observations"][1]["known_confounders"].append("<script>alert('x')</script>")
        trial = Phase5BTrial.model_validate(payload)
        object.__setattr__(trial, "content_checksum", trial.computed_content_checksum())
        report = Phase5BCalibrator(trial).build_report()
        html = render_calibration_html(report)

        self.assertIn("Phase 5B", html)
        self.assertNotIn("<script>alert('x')</script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("acct_1111111111111111", html)
        self.assertNotIn("content_1111111111111111", html)


class Phase5BPersistenceTests(unittest.TestCase):
    def test_frozen_trial_and_report_survive_repository_restart(self):
        trial = Phase5BTrial.model_validate(_base_payload(dataset_kind="authorized_real_outcomes"))
        report = Phase5BCalibrator(
            trial,
            source_artifacts_verified=True,
        ).build_report()
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Path(temp_dir) / "phase5b.sqlite3"
            first = CalibrationRepository(database)
            first.save_trial(trial)
            first.save_report(report)
            first.close()

            second = CalibrationRepository(database)
            loaded_trial = second.get_trial(trial.trial_id)
            loaded_report = second.get_report(trial.trial_id)
            second.close()

        self.assertEqual(loaded_trial, trial)
        self.assertEqual(loaded_report, report)

    def test_trial_id_cannot_be_silently_overwritten(self):
        trial = Phase5BTrial.model_validate(_base_payload())
        changed = trial.model_copy(deep=True)
        changed.human_review.notes.append("changed content")
        object.__setattr__(changed, "content_checksum", changed.computed_content_checksum())
        with tempfile.TemporaryDirectory() as temp_dir:
            repository = CalibrationRepository(Path(temp_dir) / "phase5b.sqlite3")
            repository.save_trial(trial)
            with self.assertRaises(TrialConflict):
                repository.save_trial(changed)
            repository.close()

    def test_report_must_match_the_saved_trial_checksum(self):
        trial = Phase5BTrial.model_validate(_base_payload())
        report = Phase5BCalibrator(trial).build_report()
        mismatched = report.model_copy(deep=True)
        mismatched.generated_from_checksum = "f" * 64
        with tempfile.TemporaryDirectory() as temp_dir:
            repository = CalibrationRepository(Path(temp_dir) / "phase5b.sqlite3")
            repository.save_trial(trial)
            with self.assertRaisesRegex(ValueError, "checksum"):
                repository.save_report(mismatched)
            repository.close()


if __name__ == "__main__":
    unittest.main()
