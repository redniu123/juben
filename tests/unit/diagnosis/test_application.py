import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from diagnosis.application import (
    AnalysisRunExecutionError,
    DiagnosisApplicationService,
    RunConflictError,
    RunStatus,
    SQLiteRunRepository,
)
from diagnosis.rewriting.pipeline import load_request, source_document_checksum
from diagnosis.web import create_app


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "diagnosis"
PHASE3_FIXTURE = FIXTURES / "phase3" / "constrained_rewrite_v0_1.json"
NOW = datetime(2026, 8, 27, 8, 0, tzinfo=timezone.utc)


class DiagnosisApplicationServiceTests(unittest.TestCase):
    def setUp(self):
        self.repository = SQLiteRunRepository(":memory:")
        self.request = load_request(PHASE3_FIXTURE)

    def tearDown(self):
        self.repository.close()

    def test_end_to_end_run_persists_validated_artifacts(self):
        service = DiagnosisApplicationService(
            self.repository,
            clock=lambda: NOW,
            id_factory=lambda: "run-success",
        )

        summary = service.submit_and_run(self.request)
        artifacts = service.get_artifacts(summary.run_id)

        self.assertEqual(summary.status, RunStatus.COMPLETED)
        self.assertEqual(summary.version, 3)
        self.assertEqual(summary.source_document_checksum, source_document_checksum(self.request.source_document))
        self.assertEqual(summary.external_api_calls, 0)
        self.assertIsNone(summary.product_total_score)
        self.assertEqual(artifacts.run, summary)
        self.assertEqual(len(artifacts.diagnosis.issues), 3)
        self.assertEqual(len(artifacts.rewrite.candidates), 4)
        self.assertEqual(artifacts.dashboard.candidate_count, 4)
        self.assertIsNone(artifacts.dashboard.product_total_score)
        self.assertIn("剧本诊断与改稿看板", service.get_dashboard_html(summary.run_id))

    def test_failed_run_is_queryable_and_keeps_no_partial_artifacts(self):
        bad_request = self.request.model_copy(update={"target_issue_ids": ["issue:missing"]})
        service = DiagnosisApplicationService(
            self.repository,
            clock=lambda: NOW,
            id_factory=lambda: "run-failed",
        )

        with self.assertRaises(AnalysisRunExecutionError) as captured:
            service.submit_and_run(bad_request)

        self.assertEqual(captured.exception.run_id, "run-failed")
        record = self.repository.get("run-failed")
        self.assertEqual(record.status, RunStatus.FAILED)
        self.assertEqual(record.version, 3)
        self.assertIn("unknown Phase 2 issue", record.error)
        self.assertIsNone(record.diagnosis_payload)
        self.assertIsNone(record.rewrite_payload)
        self.assertIsNone(record.dashboard_payload)

    def test_repository_rejects_stale_optimistic_version(self):
        payload = self.request.model_dump(mode="json")
        record = self.repository.create(
            run_id="run-conflict",
            request_checksum="1" * 64,
            source_document_checksum="2" * 64,
            request_payload=payload,
            created_at=NOW,
        )
        self.assertEqual(record.version, 1)

        with self.assertRaisesRegex(RunConflictError, "expected 99"):
            self.repository.transition(
                record.run_id,
                expected_version=99,
                status=RunStatus.RUNNING,
                updated_at=NOW,
            )

    def test_completed_artifacts_survive_repository_restart(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "persistent.sqlite3"
            first_repository = SQLiteRunRepository(database_path)
            service = DiagnosisApplicationService(
                first_repository,
                clock=lambda: NOW,
                id_factory=lambda: "run-persisted",
            )
            service.submit_and_run(self.request)
            first_repository.close()

            reopened_repository = SQLiteRunRepository(database_path)
            reopened_service = DiagnosisApplicationService(reopened_repository)
            try:
                artifacts = reopened_service.get_artifacts("run-persisted")
                self.assertEqual(artifacts.run.status, RunStatus.COMPLETED)
                self.assertEqual(len(artifacts.rewrite.candidates), 4)
                self.assertEqual(artifacts.dashboard.external_api_calls, 0)
            finally:
                reopened_repository.close()


class DiagnosisStandaloneApiTests(unittest.TestCase):
    def test_http_submission_is_queued_then_worker_completes_it(self):
        request = load_request(PHASE3_FIXTURE)
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "runs.sqlite3"
            with TestClient(create_app(database_path)) as client:
                created = client.post("/diagnosis/runs", json=request.model_dump(mode="json"))
                self.assertEqual(created.status_code, 202, created.text)
                summary = created.json()
                self.assertEqual(summary["status"], "queued")
                self.assertEqual(summary["version"], 1)
                self.assertEqual(summary["external_api_calls"], 0)
                self.assertIsNone(summary["product_total_score"])

                run_id = summary["run_id"]
                status_response = client.get(f"/diagnosis/runs/{run_id}")
                self.assertEqual(status_response.status_code, 200)
                self.assertEqual(status_response.json()["version"], 1)

                pending_artifacts = client.get(f"/diagnosis/runs/{run_id}/artifacts")
                self.assertEqual(pending_artifacts.status_code, 409)

                completed = client.app.state.diagnosis_worker.run_once()
                self.assertIsNotNone(completed)
                self.assertEqual(completed.status, RunStatus.COMPLETED)

                status_response = client.get(f"/diagnosis/runs/{run_id}")
                self.assertEqual(status_response.status_code, 200)
                self.assertEqual(status_response.json()["version"], 3)

                artifact_response = client.get(f"/diagnosis/runs/{run_id}/artifacts")
                self.assertEqual(artifact_response.status_code, 200)
                artifacts = artifact_response.json()
                self.assertEqual(len(artifacts["diagnosis"]["issues"]), 3)
                self.assertEqual(len(artifacts["rewrite"]["candidates"]), 4)
                self.assertEqual(artifacts["dashboard"]["phase"], "phase4")

                dashboard_response = client.get(f"/diagnosis/runs/{run_id}/dashboard")
                self.assertEqual(dashboard_response.status_code, 200)
                self.assertIn("text/html", dashboard_response.headers["content-type"])
                self.assertIn("剧本诊断与改稿看板", dashboard_response.text)

                self.assertEqual(client.get("/diagnosis/runs/not-found").status_code, 404)
                health = client.get("/health").json()
                self.assertEqual(health["mode"], "experimental-offline")
                self.assertEqual(health["execution"], "external-worker")


if __name__ == "__main__":
    unittest.main()
