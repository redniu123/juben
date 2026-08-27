import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from diagnosis.application import (
    AnalysisRunExecutionError,
    DiagnosisApplicationService,
    InvalidArtifactStateError,
    OfflineRunWorker,
    RunStatus,
    SQLiteRunRepository,
)
from diagnosis.application.worker import main as worker_main
from diagnosis.rewriting.pipeline import load_request


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "diagnosis"
PHASE3_FIXTURE = FIXTURES / "phase3" / "constrained_rewrite_v0_1.json"
NOW = datetime(2026, 8, 27, 9, 0, tzinfo=timezone.utc)


class OfflineRunWorkerTests(unittest.TestCase):
    def setUp(self):
        self.repository = SQLiteRunRepository(":memory:")
        self.request = load_request(PHASE3_FIXTURE)

    def tearDown(self):
        self.repository.close()

    def test_submit_stays_queued_until_worker_claims_and_executes_it(self):
        service = DiagnosisApplicationService(
            self.repository,
            clock=lambda: NOW,
            id_factory=lambda: "run-queued",
        )
        worker = OfflineRunWorker(service)

        queued = service.submit(self.request)

        self.assertEqual(queued.status, RunStatus.QUEUED)
        self.assertEqual(queued.version, 1)
        with self.assertRaises(InvalidArtifactStateError):
            service.get_artifacts(queued.run_id)

        completed = worker.run_once()

        self.assertIsNotNone(completed)
        assert completed is not None
        self.assertEqual(completed.run_id, queued.run_id)
        self.assertEqual(completed.status, RunStatus.COMPLETED)
        self.assertEqual(completed.version, 3)
        self.assertEqual(completed.external_api_calls, 0)
        self.assertIsNone(completed.product_total_score)
        self.assertEqual(service.get_artifacts(queued.run_id).run, completed)

    def test_empty_worker_poll_is_a_noop(self):
        service = DiagnosisApplicationService(self.repository, clock=lambda: NOW)

        self.assertIsNone(OfflineRunWorker(service).run_once())

    def test_worker_cli_empty_queue_output_remains_exact_and_stable(self):
        output = io.StringIO()

        with redirect_stdout(output):
            exit_code = worker_main(["--database", ":memory:", "--worker-id", "worker-empty"])

        self.assertEqual(exit_code, 0)
        self.assertEqual(json.loads(output.getvalue()), {"processed": False, "run": None})

    def test_worker_failure_is_persisted_without_partial_artifacts(self):
        bad_request = self.request.model_copy(update={"target_issue_ids": ["issue:missing"]})
        service = DiagnosisApplicationService(
            self.repository,
            clock=lambda: NOW,
            id_factory=lambda: "run-worker-failed",
        )
        queued = service.submit(bad_request)

        with self.assertRaisesRegex(
            AnalysisRunExecutionError,
            "analysis run run-worker-failed failed",
        ):
            OfflineRunWorker(service).run_once()

        failed = self.repository.get(queued.run_id)
        self.assertEqual(failed.status, RunStatus.FAILED)
        self.assertEqual(failed.version, 3)
        self.assertIn("unknown Phase 2 issue", failed.error)
        self.assertIsNone(failed.diagnosis_payload)
        self.assertIsNone(failed.rewrite_payload)
        self.assertIsNone(failed.dashboard_payload)

    def test_worker_claim_is_atomic_across_repository_connections(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "atomic.sqlite3"
            submit_repository = SQLiteRunRepository(database_path)
            service = DiagnosisApplicationService(
                submit_repository,
                clock=lambda: NOW,
                id_factory=lambda: "run-atomic",
            )
            queued = service.submit(self.request)
            first_repository = SQLiteRunRepository(database_path)
            second_repository = SQLiteRunRepository(database_path)
            try:
                first_claim = first_repository.claim_next_queued(updated_at=NOW)
                second_claim = second_repository.claim_next_queued(updated_at=NOW)

                self.assertIsNotNone(first_claim)
                assert first_claim is not None
                self.assertEqual(first_claim.run_id, queued.run_id)
                self.assertEqual(first_claim.status, RunStatus.RUNNING)
                self.assertEqual(first_claim.version, 2)
                self.assertIsNone(second_claim)
            finally:
                second_repository.close()
                first_repository.close()
                submit_repository.close()

    def test_queued_run_survives_restart_and_is_completed_by_new_worker(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "restart.sqlite3"
            first_repository = SQLiteRunRepository(database_path)
            first_service = DiagnosisApplicationService(
                first_repository,
                clock=lambda: NOW,
                id_factory=lambda: "run-after-restart",
            )
            queued = first_service.submit(self.request)
            first_repository.close()

            reopened_repository = SQLiteRunRepository(database_path)
            reopened_service = DiagnosisApplicationService(
                reopened_repository,
                clock=lambda: NOW,
            )
            try:
                completed = OfflineRunWorker(reopened_service).run_once()

                self.assertIsNotNone(completed)
                assert completed is not None
                self.assertEqual(completed.run_id, queued.run_id)
                self.assertEqual(completed.status, RunStatus.COMPLETED)
                self.assertEqual(reopened_service.get_artifacts(queued.run_id).run, completed)
            finally:
                reopened_repository.close()

    def test_worker_rejects_a_tampered_persisted_request_checksum(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "tampered.sqlite3"
            repository = SQLiteRunRepository(database_path)
            service = DiagnosisApplicationService(
                repository,
                clock=lambda: NOW,
                id_factory=lambda: "run-tampered",
            )
            queued = service.submit(self.request)
            repository.close()

            connection = sqlite3.connect(database_path)
            try:
                request_payload = self.request.model_dump(mode="json")
                request_payload["target_issue_ids"] = ["issue:missing"]
                connection.execute(
                    "UPDATE diagnosis_analysis_runs SET request_json = ? WHERE run_id = ?",
                    (json.dumps(request_payload), queued.run_id),
                )
                connection.commit()
            finally:
                connection.close()

            reopened_repository = SQLiteRunRepository(database_path)
            try:
                with self.assertRaisesRegex(
                    AnalysisRunExecutionError,
                    "stored request checksum mismatch",
                ):
                    OfflineRunWorker(
                        DiagnosisApplicationService(reopened_repository, clock=lambda: NOW)
                    ).run_once()

                failed = reopened_repository.get(queued.run_id)
                self.assertEqual(failed.status, RunStatus.FAILED)
                self.assertIn("stored request checksum mismatch", failed.error)
            finally:
                reopened_repository.close()

    def test_worker_cli_processes_one_run_and_reports_stable_boundaries(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "worker-cli.sqlite3"
            repository = SQLiteRunRepository(database_path)
            service = DiagnosisApplicationService(
                repository,
                clock=lambda: NOW,
                id_factory=lambda: "run-cli",
            )
            service.submit(self.request)
            repository.close()
            output = io.StringIO()

            with redirect_stdout(output):
                exit_code = worker_main(
                    [
                        "--database",
                        str(database_path),
                        "--worker-id",
                        "worker-cli",
                        "--lease-seconds",
                        "45",
                        "--max-recovery-attempts",
                        "4",
                    ]
                )

            payload = json.loads(output.getvalue())
            self.assertEqual(exit_code, 0)
            self.assertTrue(payload["processed"])
            self.assertEqual(payload["disposition"], "completed")
            self.assertEqual(payload["run"]["run_id"], "run-cli")
            self.assertEqual(payload["run"]["status"], "completed")
            self.assertEqual(payload["run"]["max_recovery_attempts"], 4)
            self.assertEqual(payload["run"]["external_api_calls"], 0)
            self.assertIsNone(payload["run"]["product_total_score"])
            self.assertEqual(payload["attempt"]["worker_id"], "worker-cli")
            self.assertEqual(payload["attempt"]["status"], "completed")
            self.assertEqual(payload["attempt"]["fencing_token"], 2)

    def test_worker_cli_distinguishes_dead_letter_without_exposing_request(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "worker-dead-letter.sqlite3"
            repository = SQLiteRunRepository(database_path)
            expired_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            service = DiagnosisApplicationService(
                repository,
                clock=lambda: expired_at - timedelta(seconds=1),
                id_factory=lambda: "run-cli-dead-letter",
            )
            service.submit(self.request)
            repository.claim_next(
                worker_id="worker-crashed",
                attempt_id="attempt-crashed",
                now=expired_at - timedelta(seconds=1),
                lease_expires_at=expired_at,
                max_recovery_attempts=0,
            )
            repository.close()
            output = io.StringIO()

            with redirect_stdout(output):
                exit_code = worker_main(
                    ["--database", str(database_path), "--worker-id", "worker-recovery"]
                )

            rendered = output.getvalue()
            payload = json.loads(rendered)
            self.assertEqual(exit_code, 0)
            self.assertTrue(payload["processed"])
            self.assertEqual(payload["disposition"], "dead_letter")
            self.assertEqual(payload["run"]["status"], "dead_letter")
            self.assertEqual(payload["attempt"]["status"], "expired")
            self.assertNotIn("request_payload", rendered)
            self.assertNotIn(self.request.source_document.segments[0].text, rendered)


if __name__ == "__main__":
    unittest.main()
