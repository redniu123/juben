import hashlib
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from diagnosis.application import (
    AttemptStatus,
    DEFAULT_MAX_RECOVERY_ATTEMPTS,
    AnalysisRunExecutionError,
    DiagnosisApplicationService,
    InvalidLeaseError,
    InvalidRunTransitionError,
    OfflineRunWorker,
    RunConflictError,
    RunStatus,
    SQLiteRunRepository,
    StaleWorkerError,
    SchemaMigrationError,
)
from diagnosis.rewriting.pipeline import load_request, source_document_checksum
from diagnosis.web import create_app


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "diagnosis"
PHASE3_FIXTURE = FIXTURES / "phase3" / "constrained_rewrite_v0_1.json"
T0 = datetime(2026, 8, 27, 10, 0, tzinfo=timezone.utc)


class MutableClock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value

    def advance(self, seconds: int) -> None:
        self.value += timedelta(seconds=seconds)


class WorkerLeaseRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.repository = SQLiteRunRepository(":memory:")
        self.request = load_request(PHASE3_FIXTURE)
        self.clock = MutableClock(T0)
        self.service = DiagnosisApplicationService(
            self.repository,
            clock=self.clock,
            id_factory=lambda: "run-lease",
        )

    def tearDown(self):
        self.repository.close()

    def _claim(self, worker_id: str, attempt_id: str, *, max_recoveries: int = 2):
        return self.repository.claim_next(
            worker_id=worker_id,
            attempt_id=attempt_id,
            now=self.clock(),
            lease_expires_at=self.clock() + timedelta(seconds=30),
            max_recovery_attempts=max_recoveries,
        )

    def test_claim_creates_attempt_worker_lease_and_fencing_token(self):
        queued = self.service.submit(self.request)

        claim = self._claim("worker-a", "attempt-a")

        self.assertIsNotNone(claim)
        assert claim is not None
        self.assertEqual(claim.disposition, "claimed")
        self.assertEqual(claim.run.run_id, queued.run_id)
        self.assertEqual(claim.run.status, RunStatus.RUNNING)
        self.assertEqual(claim.run.version, 2)
        self.assertEqual(claim.run.current_attempt_id, "attempt-a")
        self.assertEqual(claim.run.current_worker_id, "worker-a")
        self.assertEqual(claim.run.lease_expires_at, T0 + timedelta(seconds=30))
        self.assertEqual(claim.run.recovery_count, 0)
        self.assertEqual(claim.attempt.status, AttemptStatus.RUNNING)
        self.assertEqual(claim.attempt.attempt_number, 1)
        self.assertEqual(claim.attempt.fencing_token, 2)
        self.assertIsNone(claim.attempt.previous_attempt_id)

    def test_unexpired_run_cannot_be_claimed_but_expired_run_is_recovered(self):
        self.service.submit(self.request)
        first = self._claim("worker-a", "attempt-a")
        assert first is not None

        self.clock.advance(29)
        self.assertIsNone(self._claim("worker-b", "attempt-too-early"))
        self.clock.advance(1)
        recovered = self._claim("worker-b", "attempt-b")

        self.assertIsNotNone(recovered)
        assert recovered is not None
        self.assertEqual(recovered.disposition, "recovered")
        self.assertEqual(recovered.run.status, RunStatus.RUNNING)
        self.assertEqual(recovered.run.version, 3)
        self.assertEqual(recovered.run.recovery_count, 1)
        self.assertEqual(recovered.attempt.attempt_number, 2)
        self.assertEqual(recovered.attempt.fencing_token, 3)
        self.assertEqual(recovered.attempt.previous_attempt_id, "attempt-a")
        expired = self.repository.get_attempt("attempt-a")
        self.assertEqual(expired.status, AttemptStatus.EXPIRED)
        self.assertEqual(expired.outcome, "lease_expired")
        self.assertEqual(expired.finished_at, self.clock())

    def test_old_worker_cannot_complete_fail_or_heartbeat_after_recovery(self):
        self.service.submit(self.request)
        first = self._claim("worker-a", "attempt-a")
        assert first is not None
        self.clock.advance(30)
        recovered = self._claim("worker-b", "attempt-b")
        assert recovered is not None
        completed = self.service._execute_claim(recovered)
        self.assertEqual(completed.status, RunStatus.COMPLETED)

        stale = dict(
            run_id=first.run.run_id,
            attempt_id=first.attempt.attempt_id,
            worker_id=first.attempt.worker_id,
            fencing_token=first.attempt.fencing_token,
            expected_version=first.run.version,
            now=self.clock(),
        )
        with self.assertRaises(StaleWorkerError):
            self.repository.complete_attempt(
                **stale,
                diagnosis_payload={},
                rewrite_payload={},
                dashboard_payload={},
                external_api_calls=0,
            )
        with self.assertRaises(StaleWorkerError):
            self.repository.fail_attempt(
                **stale,
                error_class="RuntimeError",
                error_message="stale",
                terminal_reason="business_failure",
                external_api_calls=0,
            )
        with self.assertRaises(StaleWorkerError):
            self.repository.heartbeat(
                **stale,
                lease_expires_at=self.clock() + timedelta(seconds=60),
            )

        current = self.repository.get(first.run.run_id)
        self.assertEqual(current.current_attempt_id, recovered.attempt.attempt_id)
        self.assertEqual(current.status, RunStatus.COMPLETED)

    def test_stale_completion_conflict_is_not_masked_by_a_failed_write(self):
        self.service.submit(self.request)
        claim = self._claim("worker-a", "attempt-a")
        assert claim is not None
        self.clock.advance(30)

        with self.assertRaises(StaleWorkerError):
            self.service._execute_claim(claim)

        unchanged = self.repository.get(claim.run.run_id)
        self.assertEqual(unchanged.status, RunStatus.RUNNING)
        self.assertIsNone(unchanged.error)
        self.assertEqual(self.repository.get_attempt("attempt-a").status, AttemptStatus.RUNNING)

    def test_current_worker_heartbeat_extends_lease_and_increments_version(self):
        self.service.submit(self.request)
        claim = self._claim("worker-a", "attempt-a")
        assert claim is not None
        self.clock.advance(10)

        heartbeat = self.repository.heartbeat(
            run_id=claim.run.run_id,
            attempt_id=claim.attempt.attempt_id,
            worker_id=claim.attempt.worker_id,
            fencing_token=claim.attempt.fencing_token,
            expected_version=claim.run.version,
            now=self.clock(),
            lease_expires_at=self.clock() + timedelta(seconds=50),
        )

        self.assertEqual(heartbeat.run.version, 3)
        self.assertEqual(heartbeat.run.lease_expires_at, T0 + timedelta(seconds=60))
        self.assertEqual(heartbeat.attempt.last_heartbeat_at, T0 + timedelta(seconds=10))
        self.assertEqual(heartbeat.attempt.lease_expires_at, T0 + timedelta(seconds=60))

    def test_heartbeat_rejects_expired_or_non_extending_lease(self):
        self.service.submit(self.request)
        claim = self._claim("worker-a", "attempt-a")
        assert claim is not None
        self.clock.advance(10)
        common = dict(
            run_id=claim.run.run_id,
            attempt_id=claim.attempt.attempt_id,
            worker_id=claim.attempt.worker_id,
            fencing_token=claim.attempt.fencing_token,
            expected_version=claim.run.version,
            now=self.clock(),
        )

        with self.assertRaises(InvalidLeaseError):
            self.repository.heartbeat(
                **common,
                lease_expires_at=self.clock() - timedelta(seconds=1),
            )
        with self.assertRaises(InvalidLeaseError):
            self.repository.heartbeat(
                **common,
                lease_expires_at=T0 + timedelta(seconds=30),
            )
        with self.assertRaises(InvalidLeaseError):
            self.repository.heartbeat(
                **(common | {"now": T0 - timedelta(seconds=1)}),
                lease_expires_at=T0 + timedelta(seconds=40),
            )

    def test_recovery_limit_moves_run_to_dead_letter_and_it_is_not_reclaimed(self):
        self.service.submit(self.request)
        first = self._claim("worker-a", "attempt-a", max_recoveries=1)
        assert first is not None
        self.clock.advance(30)
        second = self._claim("worker-b", "attempt-b", max_recoveries=99)
        assert second is not None
        self.assertEqual(second.run.recovery_count, 1)
        self.assertEqual(second.run.max_recovery_attempts, 1)
        self.clock.advance(30)

        dead = self._claim("worker-c", "attempt-c", max_recoveries=99)

        self.assertIsNotNone(dead)
        assert dead is not None
        self.assertEqual(dead.disposition, "dead_letter")
        self.assertEqual(dead.run.status, RunStatus.DEAD_LETTER)
        self.assertEqual(dead.run.terminal_reason, "recovery_exhausted")
        self.assertIsNone(dead.run.lease_expires_at)
        self.assertEqual(self.repository.get_attempt("attempt-b").status, AttemptStatus.EXPIRED)
        self.assertIsNone(self._claim("worker-d", "attempt-d"))

    def test_deterministic_business_failure_is_terminal_and_not_retried(self):
        bad = self.request.model_copy(update={"target_issue_ids": ["issue:missing"]})
        service = DiagnosisApplicationService(
            self.repository,
            clock=self.clock,
            id_factory=lambda: "run-business-failed",
        )
        service.submit(bad)
        worker = OfflineRunWorker(
            service,
            worker_id="worker-a",
            lease_seconds=30,
            attempt_id_factory=lambda: "attempt-failed",
        )

        with self.assertRaises(AnalysisRunExecutionError):
            worker.run_once()

        failed = self.repository.get("run-business-failed")
        attempt = self.repository.get_attempt("attempt-failed")
        self.assertEqual(failed.status, RunStatus.FAILED)
        self.assertEqual(failed.terminal_reason, "business_failure")
        self.assertIsNone(failed.diagnosis_payload)
        self.assertEqual(attempt.status, AttemptStatus.FAILED)
        self.assertIn("unknown Phase 2 issue", attempt.error_message)
        self.clock.advance(300)
        self.assertIsNone(
            self.repository.claim_next(
                worker_id="worker-b",
                attempt_id="attempt-never",
                now=self.clock(),
                lease_expires_at=self.clock() + timedelta(seconds=30),
                max_recovery_attempts=2,
            )
        )

    def test_source_checksum_tampering_is_terminal(self):
        queued = self.service.submit(self.request)
        self.repository._connection.execute(
            "UPDATE diagnosis_analysis_runs SET source_document_checksum = ? WHERE run_id = ?",
            ("f" * 64, queued.run_id),
        )
        self.repository._connection.commit()
        worker = OfflineRunWorker(
            self.service,
            worker_id="worker-a",
            attempt_id_factory=lambda: "attempt-source-tampered",
        )

        with self.assertRaisesRegex(AnalysisRunExecutionError, "source document checksum mismatch"):
            worker.run_once()

        failed = self.repository.get(queued.run_id)
        self.assertEqual(failed.status, RunStatus.FAILED)
        self.assertIsNone(failed.dashboard_payload)

    def test_invalid_stored_schema_with_matching_checksum_is_terminal(self):
        queued = self.service.submit(self.request)
        payload = self.request.model_dump(mode="json")
        del payload["source_document"]
        canonical = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        checksum = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        self.repository._connection.execute(
            """
            UPDATE diagnosis_analysis_runs
            SET request_json = ?, request_checksum = ? WHERE run_id = ?
            """,
            (canonical, checksum, queued.run_id),
        )
        self.repository._connection.commit()

        with self.assertRaises(AnalysisRunExecutionError):
            OfflineRunWorker(
                self.service,
                worker_id="worker-invalid-schema",
                attempt_id_factory=lambda: "attempt-invalid-schema",
            ).run_once()

        failed = self.repository.get(queued.run_id)
        self.assertEqual(failed.status, RunStatus.FAILED)
        self.assertEqual(failed.terminal_reason, "input_validation_failure")

    def test_different_queued_runs_are_claimed_as_distinct_work(self):
        ids = iter(("run-one", "run-two"))
        service = DiagnosisApplicationService(
            self.repository,
            clock=self.clock,
            id_factory=lambda: next(ids),
        )
        service.submit(self.request)
        service.submit(self.request)

        first = self._claim("worker-a", "attempt-one")
        second = self._claim("worker-b", "attempt-two")

        assert first is not None and second is not None
        self.assertNotEqual(first.run.run_id, second.run.run_id)
        self.assertNotEqual(first.attempt.attempt_id, second.attempt.attempt_id)

    def test_two_connections_cannot_recover_the_same_expired_run(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "recover-atomic.sqlite3"
            seed = SQLiteRunRepository(database_path)
            service = DiagnosisApplicationService(
                seed,
                clock=self.clock,
                id_factory=lambda: "run-recover-atomic",
            )
            service.submit(self.request)
            seed.claim_next(
                worker_id="worker-a",
                attempt_id="attempt-a",
                now=T0,
                lease_expires_at=T0 + timedelta(seconds=10),
                max_recovery_attempts=2,
            )
            first = SQLiteRunRepository(database_path)
            second = SQLiteRunRepository(database_path)
            try:
                recovered = first.claim_next(
                    worker_id="worker-b",
                    attempt_id="attempt-b",
                    now=T0 + timedelta(seconds=10),
                    lease_expires_at=T0 + timedelta(seconds=40),
                    max_recovery_attempts=2,
                )
                duplicate = second.claim_next(
                    worker_id="worker-c",
                    attempt_id="attempt-c",
                    now=T0 + timedelta(seconds=10),
                    lease_expires_at=T0 + timedelta(seconds=40),
                    max_recovery_attempts=2,
                )
                self.assertIsNotNone(recovered)
                self.assertIsNone(duplicate)
            finally:
                second.close()
                first.close()
                seed.close()


class ManualRequeueTests(unittest.TestCase):
    def setUp(self):
        self.repository = SQLiteRunRepository(":memory:")
        self.request = load_request(PHASE3_FIXTURE)
        self.clock = MutableClock(T0)
        self.service = DiagnosisApplicationService(
            self.repository,
            clock=self.clock,
            id_factory=lambda: "run-requeue",
        )

    def tearDown(self):
        self.repository.close()

    def _dead_letter(self):
        self.service.submit(self.request)
        self.repository.claim_next(
            worker_id="worker-a",
            attempt_id="attempt-a",
            now=self.clock(),
            lease_expires_at=self.clock() + timedelta(seconds=1),
            max_recovery_attempts=0,
        )
        self.clock.advance(1)
        dead = self.repository.claim_next(
            worker_id="worker-b",
            attempt_id="attempt-unused",
            now=self.clock(),
            lease_expires_at=self.clock() + timedelta(seconds=30),
            max_recovery_attempts=0,
        )
        assert dead is not None
        return dead.run

    def test_requeue_requires_actor_reason_provenance_and_current_version(self):
        dead = self._dead_letter()
        common = dict(run_id=dead.run_id, expected_version=dead.version)
        for kwargs in (
            {"actor_id": "", "reason": "fix", "provenance": "local-admin"},
            {"actor_id": "editor", "reason": "", "provenance": "local-admin"},
            {"actor_id": "editor", "reason": "fix", "provenance": ""},
        ):
            with self.assertRaises(ValueError):
                self.service.requeue(**common, **kwargs)
        with self.assertRaises(RunConflictError):
            self.service.requeue(
                run_id=dead.run_id,
                actor_id="editor",
                reason="reviewed",
                expected_version=dead.version - 1,
                provenance="local-admin",
            )

    def test_requeue_preserves_attempt_history_and_can_run_normally(self):
        dead = self._dead_letter()

        queued = self.service.requeue(
            run_id=dead.run_id,
            actor_id="editor-001",
            reason="manual review approved another execution",
            expected_version=dead.version,
            provenance="local-admin-cli",
        )

        self.assertEqual(queued.status, RunStatus.QUEUED)
        self.assertEqual(queued.version, dead.version + 1)
        self.assertEqual(queued.recovery_count, 0)
        self.assertIsNone(queued.current_attempt_id)
        self.assertEqual(len(self.repository.list_attempts(dead.run_id)), 1)
        events = self.repository.list_audit_events(dead.run_id)
        self.assertEqual(events[-1].event_type, "manual_requeue")
        self.assertEqual(events[-1].actor_id, "editor-001")
        self.assertEqual(events[-1].reason, "manual review approved another execution")

        completed = OfflineRunWorker(
            self.service,
            worker_id="worker-after-review",
            attempt_id_factory=lambda: "attempt-after-review",
        ).run_once()
        assert completed is not None
        self.assertEqual(completed.status, RunStatus.COMPLETED)
        self.assertEqual(len(self.repository.list_attempts(dead.run_id)), 2)

    def test_failed_run_can_be_manually_requeued_without_deleting_attempt(self):
        bad = self.request.model_copy(update={"target_issue_ids": ["issue:missing"]})
        self.service.submit(bad)
        with self.assertRaises(AnalysisRunExecutionError):
            OfflineRunWorker(
                self.service,
                worker_id="worker-failed",
                attempt_id_factory=lambda: "attempt-failed-requeue",
            ).run_once()
        failed = self.repository.get("run-requeue")

        queued = self.service.requeue(
            run_id=failed.run_id,
            actor_id="editor-002",
            reason="manual review requests another controlled execution",
            expected_version=failed.version,
            provenance="local-admin-tool",
        )

        self.assertEqual(queued.status, RunStatus.QUEUED)
        self.assertEqual(
            self.repository.get_attempt("attempt-failed-requeue").status,
            AttemptStatus.FAILED,
        )

    def test_completed_queued_and_running_runs_cannot_be_requeued(self):
        completed = self.service.submit_and_run(self.request)
        with self.assertRaises(InvalidRunTransitionError):
            self.service.requeue(
                run_id=completed.run_id,
                actor_id="editor",
                reason="not allowed",
                expected_version=completed.version,
                provenance="local-admin",
            )
        service = DiagnosisApplicationService(
            self.repository,
            clock=self.clock,
            id_factory=lambda: "run-not-terminal",
        )
        queued = service.submit(self.request)
        with self.assertRaises(InvalidRunTransitionError):
            service.requeue(
                run_id=queued.run_id,
                actor_id="editor",
                reason="not allowed",
                expected_version=queued.version,
                provenance="local-admin",
            )
        running = self.repository.claim_next(
            worker_id="worker-active",
            attempt_id="attempt-active",
            now=self.clock(),
            lease_expires_at=self.clock() + timedelta(seconds=30),
            max_recovery_attempts=2,
        )
        assert running is not None
        with self.assertRaises(InvalidRunTransitionError):
            service.requeue(
                run_id=running.run.run_id,
                actor_id="editor",
                reason="not allowed",
                expected_version=running.run.version,
                provenance="local-admin",
            )


class SchemaMigrationTests(unittest.TestCase):
    def test_new_database_uses_latest_schema_and_migration_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "new.sqlite3"
            repository = SQLiteRunRepository(database_path)
            try:
                first_version = repository.schema_version
                first_columns = repository.run_columns
            finally:
                repository.close()
            reopened = SQLiteRunRepository(database_path)
            try:
                self.assertEqual(first_version, reopened.schema_version)
                self.assertEqual(first_columns, reopened.run_columns)
                self.assertIn("current_attempt_id", reopened.run_columns)
                self.assertIn("recovery_count", reopened.run_columns)
            finally:
                reopened.close()

    def test_old_database_is_upgraded_without_losing_queued_completed_or_failed(self):
        request = load_request(PHASE3_FIXTURE)
        source = SQLiteRunRepository(":memory:")
        service = DiagnosisApplicationService(
            source,
            clock=lambda: T0,
            id_factory=lambda: "completed-old",
        )
        completed = service.submit_and_run(request)
        completed_record = source.get(completed.run_id)
        bad_service = DiagnosisApplicationService(
            source,
            clock=lambda: T0,
            id_factory=lambda: "failed-old",
        )
        bad = request.model_copy(update={"target_issue_ids": ["issue:missing"]})
        with self.assertRaises(AnalysisRunExecutionError):
            bad_service.submit_and_run(bad)
        failed_record = source.get("failed-old")

        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "old.sqlite3"
            connection = sqlite3.connect(database_path)
            try:
                connection.execute(
                    """
                    CREATE TABLE diagnosis_analysis_runs (
                        run_id TEXT PRIMARY KEY, status TEXT NOT NULL, version INTEGER NOT NULL,
                        request_checksum TEXT NOT NULL, source_document_checksum TEXT NOT NULL,
                        request_json TEXT NOT NULL, diagnosis_json TEXT, rewrite_json TEXT,
                        dashboard_json TEXT, error TEXT,
                        external_api_calls INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                    )
                    """
                )
                for record in (
                    completed_record.model_copy(update={"run_id": "queued-old", "status": RunStatus.QUEUED, "version": 1, "diagnosis_payload": None, "rewrite_payload": None, "dashboard_payload": None}),
                    completed_record,
                    failed_record,
                ):
                    connection.execute(
                        """
                        INSERT INTO diagnosis_analysis_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            record.run_id, record.status.value, record.version,
                            record.request_checksum, record.source_document_checksum,
                            json.dumps(record.request_payload),
                            None if record.diagnosis_payload is None else json.dumps(record.diagnosis_payload),
                            None if record.rewrite_payload is None else json.dumps(record.rewrite_payload),
                            None if record.dashboard_payload is None else json.dumps(record.dashboard_payload),
                            record.error, record.external_api_calls,
                            record.created_at.isoformat(), record.updated_at.isoformat(),
                        ),
                    )
                connection.commit()
            finally:
                connection.close()

            migrated = SQLiteRunRepository(database_path)
            try:
                self.assertGreater(migrated.schema_version, 0)
                self.assertEqual(migrated.get("queued-old").status, RunStatus.QUEUED)
                self.assertEqual(migrated.get("completed-old").status, RunStatus.COMPLETED)
                self.assertEqual(migrated.get("failed-old").status, RunStatus.FAILED)
                self.assertEqual(migrated.get("failed-old").terminal_reason, "legacy_failure")
                self.assertEqual(migrated.list_attempts("completed-old"), [])
            finally:
                migrated.close()
        source.close()

    def test_running_run_survives_restart_and_is_recovered_after_expiry(self):
        request = load_request(PHASE3_FIXTURE)
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "running.sqlite3"
            first = SQLiteRunRepository(database_path)
            service = DiagnosisApplicationService(
                first,
                clock=lambda: T0,
                id_factory=lambda: "run-restart-running",
            )
            service.submit(request)
            first.claim_next(
                worker_id="worker-a",
                attempt_id="attempt-a",
                now=T0,
                lease_expires_at=T0 + timedelta(seconds=10),
                max_recovery_attempts=2,
            )
            first.close()

            reopened = SQLiteRunRepository(database_path)
            try:
                claim = reopened.claim_next(
                    worker_id="worker-b",
                    attempt_id="attempt-b",
                    now=T0 + timedelta(seconds=10),
                    lease_expires_at=T0 + timedelta(seconds=40),
                    max_recovery_attempts=2,
                )
                assert claim is not None
                self.assertEqual(claim.disposition, "recovered")
                self.assertEqual(claim.run.recovery_count, 1)
                self.assertEqual(reopened.get_attempt("attempt-a").status, AttemptStatus.EXPIRED)
            finally:
                reopened.close()

    def test_newer_unknown_schema_version_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "future.sqlite3"
            connection = sqlite3.connect(database_path)
            try:
                connection.execute("PRAGMA user_version = 999")
                connection.commit()
            finally:
                connection.close()

            with self.assertRaises(SchemaMigrationError):
                SQLiteRunRepository(database_path)

    def test_legacy_orphaned_running_row_becomes_a_recoverable_attempt(self):
        request = load_request(PHASE3_FIXTURE)
        payload = request.model_dump(mode="json")
        canonical = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        request_checksum = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "legacy-running.sqlite3"
            connection = sqlite3.connect(database_path)
            try:
                connection.execute(
                    """
                    CREATE TABLE diagnosis_analysis_runs (
                        run_id TEXT PRIMARY KEY, status TEXT NOT NULL, version INTEGER NOT NULL,
                        request_checksum TEXT NOT NULL, source_document_checksum TEXT NOT NULL,
                        request_json TEXT NOT NULL, diagnosis_json TEXT, rewrite_json TEXT,
                        dashboard_json TEXT, error TEXT,
                        external_api_calls INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT INTO diagnosis_analysis_runs VALUES (
                        ?, 'running', 2, ?, ?, ?, NULL, NULL, NULL, NULL, 0, ?, ?
                    )
                    """,
                    (
                        "legacy-running",
                        request_checksum,
                        source_document_checksum(request.source_document),
                        canonical,
                        T0.isoformat(),
                        T0.isoformat(),
                    ),
                )
                connection.commit()
            finally:
                connection.close()

            migrated = SQLiteRunRepository(database_path)
            try:
                legacy = migrated.get("legacy-running")
                self.assertEqual(legacy.status, RunStatus.RUNNING)
                self.assertEqual(legacy.current_worker_id, "legacy-worker-unknown")
                old_attempt = migrated.get_attempt(legacy.current_attempt_id)
                self.assertEqual(old_attempt.provenance, "schema_migration_v2")

                recovered = migrated.claim_next(
                    worker_id="worker-recovery",
                    attempt_id="attempt-recovered",
                    now=T0,
                    lease_expires_at=T0 + timedelta(seconds=30),
                    max_recovery_attempts=2,
                )
                assert recovered is not None
                self.assertEqual(recovered.disposition, "recovered")
                self.assertEqual(recovered.run.recovery_count, 1)
                self.assertEqual(
                    migrated.get_attempt(old_attempt.attempt_id).status,
                    AttemptStatus.EXPIRED,
                )
            finally:
                migrated.close()


class RecoveryHttpBoundaryTests(unittest.TestCase):
    def test_http_keeps_submission_only_boundary_and_exposes_no_worker_actions(self):
        request = load_request(PHASE3_FIXTURE)
        with tempfile.TemporaryDirectory() as temporary_directory:
            with TestClient(create_app(Path(temporary_directory) / "runs.sqlite3")) as client:
                response = client.post("/diagnosis/runs", json=request.model_dump(mode="json"))
                self.assertEqual(response.status_code, 202)
                self.assertEqual(response.json()["status"], "queued")
                self.assertEqual(response.json()["version"], 1)
                run_id = response.json()["run_id"]
                for path in (
                    f"/diagnosis/runs/{run_id}/execute",
                    f"/diagnosis/runs/{run_id}/requeue",
                    "/diagnosis/worker/run-next",
                    "/diagnosis/retry-all",
                ):
                    self.assertIn(client.post(path).status_code, {404, 405})
                repository = client.app.state.diagnosis_repository
                repository.claim_next(
                    worker_id="worker-crashed",
                    attempt_id="attempt-crashed-http",
                    now=T0,
                    lease_expires_at=T0 + timedelta(seconds=1),
                    max_recovery_attempts=0,
                )
                repository.claim_next(
                    worker_id="worker-recovery",
                    attempt_id="attempt-unused-http",
                    now=T0 + timedelta(seconds=1),
                    lease_expires_at=T0 + timedelta(seconds=31),
                    max_recovery_attempts=0,
                )
                self.assertEqual(
                    client.get(f"/diagnosis/runs/{run_id}/artifacts").status_code,
                    409,
                )
                self.assertEqual(
                    client.get(f"/diagnosis/runs/{run_id}/dashboard").status_code,
                    409,
                )
                health = client.get("/health").json()
                self.assertEqual(health["mode"], "experimental-offline")
                self.assertEqual(health["execution"], "external-worker")


if __name__ == "__main__":
    unittest.main()
