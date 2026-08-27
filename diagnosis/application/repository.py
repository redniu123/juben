"""SQLite persistence, migrations, leases, and attempt audit for diagnosis runs."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any
from uuid import uuid4

from diagnosis.application.models import (
    DEFAULT_MAX_RECOVERY_ATTEMPTS,
    AnalysisAttemptRecord,
    AnalysisRunRecord,
    AttemptStatus,
    RunAuditEvent,
    RunStatus,
    WorkerClaim,
)


SCHEMA_VERSION = 2


class RunNotFoundError(KeyError):
    pass


class RunConflictError(RuntimeError):
    pass


class InvalidRunTransitionError(RuntimeError):
    pass


class StaleWorkerError(RunConflictError):
    pass


class InvalidLeaseError(ValueError):
    pass


class SchemaMigrationError(RuntimeError):
    pass


class SQLiteRunRepository:
    """Own one SQLite connection and fail closed on schema or lease conflicts."""

    def __init__(self, database_path: str | Path = "diagnosis_runs.sqlite3") -> None:
        self.database_path = str(database_path)
        self._lock = RLock()
        self._connection = sqlite3.connect(self.database_path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        try:
            self._initialize()
        except Exception:
            self._connection.close()
            raise

    @property
    def schema_version(self) -> int:
        with self._lock:
            return int(self._connection.execute("PRAGMA user_version").fetchone()[0])

    @property
    def run_columns(self) -> set[str]:
        with self._lock:
            return {
                row["name"]
                for row in self._connection.execute(
                    "PRAGMA table_info(diagnosis_analysis_runs)"
                ).fetchall()
            }

    def _initialize(self) -> None:
        with self._lock:
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                current_version = int(
                    self._connection.execute("PRAGMA user_version").fetchone()[0]
                )
                if current_version > SCHEMA_VERSION:
                    raise SchemaMigrationError(
                        f"database schema version {current_version} is newer than supported {SCHEMA_VERSION}"
                    )
                if not self._table_exists("diagnosis_analysis_runs"):
                    self._create_latest_schema()
                else:
                    self._upgrade_legacy_run_table()
                    self._create_attempt_and_audit_tables()
                    self._migrate_legacy_running_rows()
                    self._connection.execute(
                        """
                        UPDATE diagnosis_analysis_runs
                        SET terminal_reason = 'legacy_failure'
                        WHERE status = 'failed' AND terminal_reason IS NULL
                        """
                    )
                self._connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                self._connection.commit()
            except Exception as exc:
                self._connection.rollback()
                if isinstance(exc, SchemaMigrationError):
                    raise
                raise SchemaMigrationError(f"diagnosis schema migration failed: {exc}") from exc

    def _table_exists(self, table_name: str) -> bool:
        return self._connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone() is not None

    def _create_latest_schema(self) -> None:
        self._connection.execute(
            f"""
            CREATE TABLE diagnosis_analysis_runs (
                run_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                version INTEGER NOT NULL,
                request_checksum TEXT NOT NULL,
                source_document_checksum TEXT NOT NULL,
                request_json TEXT NOT NULL,
                diagnosis_json TEXT,
                rewrite_json TEXT,
                dashboard_json TEXT,
                error TEXT,
                current_attempt_id TEXT,
                current_worker_id TEXT,
                lease_expires_at TEXT,
                recovery_count INTEGER NOT NULL DEFAULT 0,
                max_recovery_attempts INTEGER NOT NULL DEFAULT {DEFAULT_MAX_RECOVERY_ATTEMPTS},
                terminal_reason TEXT,
                external_api_calls INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self._create_attempt_and_audit_tables()

    def _upgrade_legacy_run_table(self) -> None:
        existing = {
            row["name"]
            for row in self._connection.execute(
                "PRAGMA table_info(diagnosis_analysis_runs)"
            ).fetchall()
        }
        additions = {
            "current_attempt_id": "TEXT",
            "current_worker_id": "TEXT",
            "lease_expires_at": "TEXT",
            "recovery_count": "INTEGER NOT NULL DEFAULT 0",
            "max_recovery_attempts": (
                f"INTEGER NOT NULL DEFAULT {DEFAULT_MAX_RECOVERY_ATTEMPTS}"
            ),
            "terminal_reason": "TEXT",
        }
        for column, declaration in additions.items():
            if column not in existing:
                self._connection.execute(
                    f"ALTER TABLE diagnosis_analysis_runs ADD COLUMN {column} {declaration}"
                )

    def _create_attempt_and_audit_tables(self) -> None:
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS diagnosis_analysis_attempts (
                attempt_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                attempt_number INTEGER NOT NULL,
                worker_id TEXT NOT NULL,
                fencing_token INTEGER NOT NULL,
                status TEXT NOT NULL,
                claimed_at TEXT NOT NULL,
                lease_expires_at TEXT NOT NULL,
                last_heartbeat_at TEXT NOT NULL,
                finished_at TEXT,
                outcome TEXT,
                error_class TEXT,
                error_message TEXT,
                previous_attempt_id TEXT,
                provenance TEXT NOT NULL,
                FOREIGN KEY (run_id) REFERENCES diagnosis_analysis_runs(run_id),
                UNIQUE (run_id, attempt_number)
            )
            """
        )
        self._connection.execute(
            """
            CREATE INDEX IF NOT EXISTS diagnosis_attempts_run_idx
            ON diagnosis_analysis_attempts(run_id, attempt_number)
            """
        )
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS diagnosis_run_audit_events (
                event_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                reason TEXT NOT NULL,
                provenance TEXT NOT NULL,
                from_status TEXT NOT NULL,
                to_status TEXT NOT NULL,
                run_version INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (run_id) REFERENCES diagnosis_analysis_runs(run_id)
            )
            """
        )

    def _migrate_legacy_running_rows(self) -> None:
        rows = self._connection.execute(
            """
            SELECT run_id, version, updated_at
            FROM diagnosis_analysis_runs
            WHERE status = 'running' AND current_attempt_id IS NULL
            """
        ).fetchall()
        for row in rows:
            attempt_id = f"legacy-{row['run_id']}-attempt-1"
            lease_time = datetime.fromisoformat(row["updated_at"])
            timestamp = _utc_text(lease_time)
            claimed_at = _utc_text(lease_time - timedelta(microseconds=1))
            self._connection.execute(
                """
                INSERT INTO diagnosis_analysis_attempts (
                    attempt_id, run_id, attempt_number, worker_id, fencing_token,
                    status, claimed_at, lease_expires_at, last_heartbeat_at,
                    previous_attempt_id, provenance
                ) VALUES (?, ?, 1, 'legacy-worker-unknown', ?, 'running', ?, ?, ?, NULL, ?)
                """,
                (
                    attempt_id,
                    row["run_id"],
                    row["version"],
                    claimed_at,
                    timestamp,
                    claimed_at,
                    "schema_migration_v2",
                ),
            )
            self._connection.execute(
                """
                UPDATE diagnosis_analysis_runs
                SET current_attempt_id = ?, current_worker_id = 'legacy-worker-unknown',
                    lease_expires_at = ?
                WHERE run_id = ?
                """,
                (attempt_id, timestamp, row["run_id"]),
            )

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def create(
        self,
        *,
        run_id: str,
        request_checksum: str,
        source_document_checksum: str,
        request_payload: dict[str, Any],
        created_at: datetime,
        max_recovery_attempts: int = DEFAULT_MAX_RECOVERY_ATTEMPTS,
    ) -> AnalysisRunRecord:
        if max_recovery_attempts < 0:
            raise ValueError("max_recovery_attempts must be non-negative")
        timestamp = _utc_text(created_at)
        with self._lock, self._connection:
            try:
                self._connection.execute(
                    """
                    INSERT INTO diagnosis_analysis_runs (
                        run_id, status, version, request_checksum,
                        source_document_checksum, request_json,
                        max_recovery_attempts, created_at, updated_at
                    ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        RunStatus.QUEUED.value,
                        request_checksum,
                        source_document_checksum,
                        _dump_json(request_payload),
                        max_recovery_attempts,
                        timestamp,
                        timestamp,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise RunConflictError(f"analysis run already exists: {run_id}") from exc
        return self.get(run_id)

    def get(self, run_id: str) -> AnalysisRunRecord:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM diagnosis_analysis_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            raise RunNotFoundError(run_id)
        return _record_from_row(row)

    def get_attempt(self, attempt_id: str) -> AnalysisAttemptRecord:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM diagnosis_analysis_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
        if row is None:
            raise RunNotFoundError(attempt_id)
        return _attempt_from_row(row)

    def list_attempts(self, run_id: str) -> list[AnalysisAttemptRecord]:
        self.get(run_id)
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT * FROM diagnosis_analysis_attempts
                WHERE run_id = ? ORDER BY attempt_number ASC
                """,
                (run_id,),
            ).fetchall()
        return [_attempt_from_row(row) for row in rows]

    def list_audit_events(self, run_id: str) -> list[RunAuditEvent]:
        self.get(run_id)
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT * FROM diagnosis_run_audit_events
                WHERE run_id = ? ORDER BY run_version ASC, created_at ASC
                """,
                (run_id,),
            ).fetchall()
        return [_audit_from_row(row) for row in rows]

    def claim_next(
        self,
        *,
        worker_id: str,
        attempt_id: str,
        now: datetime,
        lease_expires_at: datetime,
        max_recovery_attempts: int,
    ) -> WorkerClaim | None:
        return self._claim(
            run_id=None,
            worker_id=worker_id,
            attempt_id=attempt_id,
            now=now,
            lease_expires_at=lease_expires_at,
            max_recovery_attempts=max_recovery_attempts,
        )

    def claim_run(
        self,
        run_id: str,
        *,
        worker_id: str,
        attempt_id: str,
        now: datetime,
        lease_expires_at: datetime,
        max_recovery_attempts: int,
    ) -> WorkerClaim | None:
        return self._claim(
            run_id=run_id,
            worker_id=worker_id,
            attempt_id=attempt_id,
            now=now,
            lease_expires_at=lease_expires_at,
            max_recovery_attempts=max_recovery_attempts,
        )

    def _claim(
        self,
        *,
        run_id: str | None,
        worker_id: str,
        attempt_id: str,
        now: datetime,
        lease_expires_at: datetime,
        max_recovery_attempts: int,
    ) -> WorkerClaim | None:
        _require_text(worker_id, "worker_id")
        _require_text(attempt_id, "attempt_id")
        now_text = _utc_text(now)
        lease_text = _utc_text(lease_expires_at)
        if lease_expires_at <= now:
            raise InvalidLeaseError("lease_expires_at must be after now")
        if max_recovery_attempts < 0:
            raise ValueError("max_recovery_attempts must be non-negative")
        with self._lock:
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                filters = "AND run_id = ?" if run_id is not None else ""
                params: tuple[Any, ...] = (
                    (RunStatus.QUEUED.value, RunStatus.RUNNING.value, now_text, run_id)
                    if run_id is not None
                    else (RunStatus.QUEUED.value, RunStatus.RUNNING.value, now_text)
                )
                row = self._connection.execute(
                    f"""
                    SELECT * FROM diagnosis_analysis_runs
                    WHERE (
                        status = ? OR
                        (status = ? AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?)
                    ) {filters}
                    ORDER BY created_at ASC, run_id ASC
                    LIMIT 1
                    """,
                    params,
                ).fetchone()
                if row is None:
                    self._connection.commit()
                    return None
                if row["status"] == RunStatus.RUNNING.value:
                    result = self._recover_or_dead_letter(
                        row=row,
                        worker_id=worker_id,
                        attempt_id=attempt_id,
                        now_text=now_text,
                        lease_text=lease_text,
                    )
                else:
                    result = self._claim_queued(
                        row=row,
                        worker_id=worker_id,
                        attempt_id=attempt_id,
                        now_text=now_text,
                        lease_text=lease_text,
                        max_recovery_attempts=max_recovery_attempts,
                    )
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise
        return result

    def _claim_queued(
        self,
        *,
        row: sqlite3.Row,
        worker_id: str,
        attempt_id: str,
        now_text: str,
        lease_text: str,
        max_recovery_attempts: int,
    ) -> WorkerClaim:
        new_version = row["version"] + 1
        previous = self._latest_attempt_row(row["run_id"])
        attempt_number = 1 if previous is None else previous["attempt_number"] + 1
        previous_attempt_id = None if previous is None else previous["attempt_id"]
        self._insert_attempt(
            attempt_id=attempt_id,
            run_id=row["run_id"],
            attempt_number=attempt_number,
            worker_id=worker_id,
            fencing_token=new_version,
            now_text=now_text,
            lease_text=lease_text,
            previous_attempt_id=previous_attempt_id,
            provenance="queued_claim",
        )
        cursor = self._connection.execute(
            """
            UPDATE diagnosis_analysis_runs
            SET status = ?, version = ?, current_attempt_id = ?, current_worker_id = ?,
                lease_expires_at = ?, max_recovery_attempts = ?, updated_at = ?
            WHERE run_id = ? AND status = ? AND version = ?
            """,
            (
                RunStatus.RUNNING.value,
                new_version,
                attempt_id,
                worker_id,
                lease_text,
                max_recovery_attempts,
                now_text,
                row["run_id"],
                RunStatus.QUEUED.value,
                row["version"],
            ),
        )
        if cursor.rowcount != 1:
            raise RunConflictError(f"concurrent claim detected for analysis run {row['run_id']}")
        return WorkerClaim(
            disposition="claimed",
            run=_record_from_row(self._run_row(row["run_id"])),
            attempt=_attempt_from_row(self._attempt_row(attempt_id)),
        )

    def _recover_or_dead_letter(
        self,
        *,
        row: sqlite3.Row,
        worker_id: str,
        attempt_id: str,
        now_text: str,
        lease_text: str,
    ) -> WorkerClaim:
        old_attempt = self._attempt_row(row["current_attempt_id"])
        if old_attempt["status"] != AttemptStatus.RUNNING.value:
            raise RunConflictError("active run points to a non-running attempt")
        cursor = self._connection.execute(
            """
            UPDATE diagnosis_analysis_attempts
            SET status = ?, finished_at = ?, outcome = ?
            WHERE attempt_id = ? AND status = ?
            """,
            (
                AttemptStatus.EXPIRED.value,
                now_text,
                "lease_expired",
                old_attempt["attempt_id"],
                AttemptStatus.RUNNING.value,
            ),
        )
        if cursor.rowcount != 1:
            raise RunConflictError(
                f"concurrent recovery detected for analysis run {row['run_id']}"
            )
        new_version = row["version"] + 1
        if row["recovery_count"] >= row["max_recovery_attempts"]:
            error = "RecoveryLimitExceeded: worker lease recovery limit exhausted"
            cursor = self._connection.execute(
                """
                UPDATE diagnosis_analysis_runs
                SET status = ?, version = ?, current_worker_id = NULL,
                    lease_expires_at = NULL, terminal_reason = ?, error = ?, updated_at = ?
                WHERE run_id = ? AND status = ? AND version = ?
                """,
                (
                    RunStatus.DEAD_LETTER.value,
                    new_version,
                    "recovery_exhausted",
                    error,
                    now_text,
                    row["run_id"],
                    RunStatus.RUNNING.value,
                    row["version"],
                ),
            )
            if cursor.rowcount != 1:
                raise RunConflictError(
                    f"concurrent dead-letter transition detected for analysis run {row['run_id']}"
                )
            self._insert_audit_event(
                event_id=str(uuid4()),
                run_id=row["run_id"],
                event_type="dead_letter",
                actor_id="diagnosis-worker-system",
                reason="lease expired after recovery limit was exhausted",
                provenance="automatic_lease_recovery",
                from_status=RunStatus.RUNNING,
                to_status=RunStatus.DEAD_LETTER,
                run_version=new_version,
                created_at=now_text,
            )
            return WorkerClaim(
                disposition="dead_letter",
                run=_record_from_row(self._run_row(row["run_id"])),
                attempt=_attempt_from_row(self._attempt_row(old_attempt["attempt_id"])),
            )
        self._insert_attempt(
            attempt_id=attempt_id,
            run_id=row["run_id"],
            attempt_number=old_attempt["attempt_number"] + 1,
            worker_id=worker_id,
            fencing_token=new_version,
            now_text=now_text,
            lease_text=lease_text,
            previous_attempt_id=old_attempt["attempt_id"],
            provenance="lease_recovery",
        )
        cursor = self._connection.execute(
            """
            UPDATE diagnosis_analysis_runs
            SET version = ?, current_attempt_id = ?, current_worker_id = ?,
                lease_expires_at = ?, recovery_count = recovery_count + 1, updated_at = ?
            WHERE run_id = ? AND status = ? AND version = ?
            """,
            (
                new_version,
                attempt_id,
                worker_id,
                lease_text,
                now_text,
                row["run_id"],
                RunStatus.RUNNING.value,
                row["version"],
            ),
        )
        if cursor.rowcount != 1:
            raise RunConflictError(
                f"concurrent recovery detected for analysis run {row['run_id']}"
            )
        return WorkerClaim(
            disposition="recovered",
            run=_record_from_row(self._run_row(row["run_id"])),
            attempt=_attempt_from_row(self._attempt_row(attempt_id)),
        )

    def heartbeat(
        self,
        *,
        run_id: str,
        attempt_id: str,
        worker_id: str,
        fencing_token: int,
        expected_version: int,
        now: datetime,
        lease_expires_at: datetime,
    ) -> WorkerClaim:
        now_text = _utc_text(now)
        lease_text = _utc_text(lease_expires_at)
        with self._lock:
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._validate_active(
                    run_id=run_id,
                    attempt_id=attempt_id,
                    worker_id=worker_id,
                    fencing_token=fencing_token,
                    expected_version=expected_version,
                    now_text=now_text,
                )
                if lease_expires_at <= now:
                    raise InvalidLeaseError("heartbeat lease must end after current time")
                if lease_text <= run["lease_expires_at"]:
                    raise InvalidLeaseError("heartbeat lease must extend the current lease")
                if now_text < attempt["last_heartbeat_at"]:
                    raise InvalidLeaseError("heartbeat time cannot move backwards")
                new_version = run["version"] + 1
                self._connection.execute(
                    """
                    UPDATE diagnosis_analysis_attempts
                    SET lease_expires_at = ?, last_heartbeat_at = ?
                    WHERE attempt_id = ? AND status = ?
                    """,
                    (lease_text, now_text, attempt_id, AttemptStatus.RUNNING.value),
                )
                self._connection.execute(
                    """
                    UPDATE diagnosis_analysis_runs
                    SET version = ?, lease_expires_at = ?, updated_at = ?
                    WHERE run_id = ? AND version = ?
                    """,
                    (new_version, lease_text, now_text, run_id, expected_version),
                )
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise
        return WorkerClaim(
            disposition="claimed",
            run=self.get(run_id),
            attempt=self.get_attempt(attempt_id),
        )

    def complete_attempt(
        self,
        *,
        run_id: str,
        attempt_id: str,
        worker_id: str,
        fencing_token: int,
        expected_version: int,
        now: datetime,
        diagnosis_payload: dict[str, Any],
        rewrite_payload: dict[str, Any],
        dashboard_payload: dict[str, Any],
        external_api_calls: int,
    ) -> AnalysisRunRecord:
        return self._finish_attempt(
            run_id=run_id,
            attempt_id=attempt_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
            expected_version=expected_version,
            now=now,
            status=RunStatus.COMPLETED,
            attempt_status=AttemptStatus.COMPLETED,
            outcome="completed",
            diagnosis_payload=diagnosis_payload,
            rewrite_payload=rewrite_payload,
            dashboard_payload=dashboard_payload,
            error_class=None,
            error_message=None,
            terminal_reason=None,
            external_api_calls=external_api_calls,
        )

    def fail_attempt(
        self,
        *,
        run_id: str,
        attempt_id: str,
        worker_id: str,
        fencing_token: int,
        expected_version: int,
        now: datetime,
        error_class: str,
        error_message: str,
        terminal_reason: str,
        external_api_calls: int,
    ) -> AnalysisRunRecord:
        _require_text(error_class, "error_class")
        _require_text(error_message, "error_message")
        _require_text(terminal_reason, "terminal_reason")
        return self._finish_attempt(
            run_id=run_id,
            attempt_id=attempt_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
            expected_version=expected_version,
            now=now,
            status=RunStatus.FAILED,
            attempt_status=AttemptStatus.FAILED,
            outcome="business_failure",
            diagnosis_payload=None,
            rewrite_payload=None,
            dashboard_payload=None,
            error_class=error_class,
            error_message=error_message,
            terminal_reason=terminal_reason,
            external_api_calls=external_api_calls,
        )

    def _finish_attempt(
        self,
        *,
        run_id: str,
        attempt_id: str,
        worker_id: str,
        fencing_token: int,
        expected_version: int,
        now: datetime,
        status: RunStatus,
        attempt_status: AttemptStatus,
        outcome: str,
        diagnosis_payload: dict[str, Any] | None,
        rewrite_payload: dict[str, Any] | None,
        dashboard_payload: dict[str, Any] | None,
        error_class: str | None,
        error_message: str | None,
        terminal_reason: str | None,
        external_api_calls: int,
    ) -> AnalysisRunRecord:
        now_text = _utc_text(now)
        with self._lock:
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                run, _ = self._validate_active(
                    run_id=run_id,
                    attempt_id=attempt_id,
                    worker_id=worker_id,
                    fencing_token=fencing_token,
                    expected_version=expected_version,
                    now_text=now_text,
                )
                self._connection.execute(
                    """
                    UPDATE diagnosis_analysis_attempts
                    SET status = ?, finished_at = ?, outcome = ?,
                        error_class = ?, error_message = ?
                    WHERE attempt_id = ? AND status = ?
                    """,
                    (
                        attempt_status.value,
                        now_text,
                        outcome,
                        error_class,
                        error_message,
                        attempt_id,
                        AttemptStatus.RUNNING.value,
                    ),
                )
                error = None if error_class is None else f"{error_class}: {error_message}"
                cursor = self._connection.execute(
                    """
                    UPDATE diagnosis_analysis_runs
                    SET status = ?, version = version + 1, updated_at = ?,
                        diagnosis_json = ?, rewrite_json = ?, dashboard_json = ?,
                        error = ?, terminal_reason = ?, external_api_calls = ?,
                        current_worker_id = NULL, lease_expires_at = NULL
                    WHERE run_id = ? AND version = ? AND current_attempt_id = ?
                    """,
                    (
                        status.value,
                        now_text,
                        _dump_optional(diagnosis_payload),
                        _dump_optional(rewrite_payload),
                        _dump_optional(dashboard_payload),
                        error,
                        terminal_reason,
                        external_api_calls,
                        run_id,
                        run["version"],
                        attempt_id,
                    ),
                )
                if cursor.rowcount != 1:
                    raise RunConflictError(f"concurrent finish detected for analysis run {run_id}")
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise
        return self.get(run_id)

    def _validate_active(
        self,
        *,
        run_id: str,
        attempt_id: str,
        worker_id: str,
        fencing_token: int,
        expected_version: int,
        now_text: str,
    ) -> tuple[sqlite3.Row, sqlite3.Row]:
        run = self._run_row(run_id)
        if (
            run["status"] != RunStatus.RUNNING.value
            or run["current_attempt_id"] != attempt_id
            or run["current_worker_id"] != worker_id
        ):
            raise StaleWorkerError("worker no longer owns the active attempt")
        attempt = self._attempt_row(attempt_id)
        if (
            attempt["status"] != AttemptStatus.RUNNING.value
            or attempt["worker_id"] != worker_id
            or attempt["fencing_token"] != fencing_token
        ):
            raise StaleWorkerError("attempt fencing token is stale")
        if run["lease_expires_at"] <= now_text:
            raise StaleWorkerError("worker lease has expired")
        if run["version"] != expected_version:
            raise RunConflictError(
                f"analysis run {run_id} is at version {run['version']}, expected {expected_version}"
            )
        return run, attempt

    def requeue(
        self,
        run_id: str,
        *,
        actor_id: str,
        reason: str,
        expected_version: int,
        provenance: str,
        updated_at: datetime,
        event_id: str,
    ) -> AnalysisRunRecord:
        _require_text(actor_id, "actor_id")
        _require_text(reason, "reason")
        _require_text(provenance, "provenance")
        timestamp = _utc_text(updated_at)
        with self._lock:
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                row = self._run_row(run_id)
                if row["version"] != expected_version:
                    raise RunConflictError(
                        f"analysis run {run_id} is at version {row['version']}, expected {expected_version}"
                    )
                from_status = RunStatus(row["status"])
                if from_status not in {RunStatus.FAILED, RunStatus.DEAD_LETTER}:
                    raise InvalidRunTransitionError(
                        f"cannot manually requeue analysis run from {from_status.value}"
                    )
                new_version = row["version"] + 1
                self._connection.execute(
                    """
                    UPDATE diagnosis_analysis_runs
                    SET status = ?, version = ?, current_attempt_id = NULL,
                        current_worker_id = NULL, lease_expires_at = NULL,
                        recovery_count = 0, terminal_reason = NULL, error = NULL,
                        diagnosis_json = NULL, rewrite_json = NULL, dashboard_json = NULL,
                        external_api_calls = 0, updated_at = ?
                    WHERE run_id = ? AND version = ?
                    """,
                    (RunStatus.QUEUED.value, new_version, timestamp, run_id, expected_version),
                )
                self._insert_audit_event(
                    event_id=event_id,
                    run_id=run_id,
                    event_type="manual_requeue",
                    actor_id=actor_id,
                    reason=reason,
                    provenance=provenance,
                    from_status=from_status,
                    to_status=RunStatus.QUEUED,
                    run_version=new_version,
                    created_at=timestamp,
                )
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise
        return self.get(run_id)

    def claim_next_queued(self, *, updated_at: datetime) -> AnalysisRunRecord | None:
        """Compatibility wrapper for the pre-lease one-run worker API."""
        claim = self.claim_next(
            worker_id="legacy-offline-worker",
            attempt_id=str(uuid4()),
            now=updated_at,
            lease_expires_at=updated_at + timedelta(minutes=5),
            max_recovery_attempts=DEFAULT_MAX_RECOVERY_ATTEMPTS,
        )
        return None if claim is None else claim.run

    def transition(
        self,
        run_id: str,
        *,
        expected_version: int,
        status: RunStatus,
        updated_at: datetime,
        diagnosis_payload: dict[str, Any] | None = None,
        rewrite_payload: dict[str, Any] | None = None,
        dashboard_payload: dict[str, Any] | None = None,
        error: str | None = None,
        external_api_calls: int = 0,
    ) -> AnalysisRunRecord:
        """Backward-compatible optimistic transition routed through attempt fencing."""
        current = self.get(run_id)
        if current.version != expected_version:
            raise RunConflictError(
                f"analysis run {run_id} is at version {current.version}, expected {expected_version}"
            )
        if current.status == RunStatus.QUEUED and status == RunStatus.RUNNING:
            claim = self.claim_run(
                run_id,
                worker_id="legacy-transition-worker",
                attempt_id=str(uuid4()),
                now=updated_at,
                lease_expires_at=updated_at + timedelta(minutes=5),
                max_recovery_attempts=current.max_recovery_attempts,
            )
            assert claim is not None
            return claim.run
        if current.status == RunStatus.RUNNING and current.current_attempt_id:
            attempt = self.get_attempt(current.current_attempt_id)
            common = dict(
                run_id=run_id,
                attempt_id=attempt.attempt_id,
                worker_id=attempt.worker_id,
                fencing_token=attempt.fencing_token,
                expected_version=expected_version,
                now=updated_at,
            )
            if status == RunStatus.COMPLETED:
                if diagnosis_payload is None or rewrite_payload is None or dashboard_payload is None:
                    raise InvalidRunTransitionError("completed transition requires all artifacts")
                return self.complete_attempt(
                    **common,
                    diagnosis_payload=diagnosis_payload,
                    rewrite_payload=rewrite_payload,
                    dashboard_payload=dashboard_payload,
                    external_api_calls=external_api_calls,
                )
            if status == RunStatus.FAILED:
                return self.fail_attempt(
                    **common,
                    error_class="LegacyTransitionError",
                    error_message=error or "legacy transition failure",
                    terminal_reason="business_failure",
                    external_api_calls=external_api_calls,
                )
        raise InvalidRunTransitionError(
            f"cannot transition analysis run from {current.status.value} to {status.value}"
        )

    def _insert_attempt(
        self,
        *,
        attempt_id: str,
        run_id: str,
        attempt_number: int,
        worker_id: str,
        fencing_token: int,
        now_text: str,
        lease_text: str,
        previous_attempt_id: str | None,
        provenance: str,
    ) -> None:
        try:
            self._connection.execute(
                """
                INSERT INTO diagnosis_analysis_attempts (
                    attempt_id, run_id, attempt_number, worker_id, fencing_token,
                    status, claimed_at, lease_expires_at, last_heartbeat_at,
                    previous_attempt_id, provenance
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attempt_id,
                    run_id,
                    attempt_number,
                    worker_id,
                    fencing_token,
                    AttemptStatus.RUNNING.value,
                    now_text,
                    lease_text,
                    now_text,
                    previous_attempt_id,
                    provenance,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise RunConflictError(f"attempt already exists or is out of sequence: {attempt_id}") from exc

    def _insert_audit_event(
        self,
        *,
        event_id: str,
        run_id: str,
        event_type: str,
        actor_id: str,
        reason: str,
        provenance: str,
        from_status: RunStatus,
        to_status: RunStatus,
        run_version: int,
        created_at: str,
    ) -> None:
        self._connection.execute(
            """
            INSERT INTO diagnosis_run_audit_events (
                event_id, run_id, event_type, actor_id, reason, provenance,
                from_status, to_status, run_version, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                run_id,
                event_type,
                actor_id,
                reason,
                provenance,
                from_status.value,
                to_status.value,
                run_version,
                created_at,
            ),
        )

    def _latest_attempt_row(self, run_id: str) -> sqlite3.Row | None:
        return self._connection.execute(
            """
            SELECT * FROM diagnosis_analysis_attempts
            WHERE run_id = ? ORDER BY attempt_number DESC LIMIT 1
            """,
            (run_id,),
        ).fetchone()

    def _run_row(self, run_id: str) -> sqlite3.Row:
        row = self._connection.execute(
            "SELECT * FROM diagnosis_analysis_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            raise RunNotFoundError(run_id)
        return row

    def _attempt_row(self, attempt_id: str) -> sqlite3.Row:
        row = self._connection.execute(
            "SELECT * FROM diagnosis_analysis_attempts WHERE attempt_id = ?",
            (attempt_id,),
        ).fetchone()
        if row is None:
            raise RunNotFoundError(attempt_id)
        return row


def _require_text(value: str, field_name: str) -> None:
    if not value or not value.strip():
        raise ValueError(f"{field_name} must be non-empty")


def _utc_text(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _dump_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _dump_optional(payload: dict[str, Any] | None) -> str | None:
    return None if payload is None else _dump_json(payload)


def _load_optional(payload: str | None) -> dict[str, Any] | None:
    return None if payload is None else json.loads(payload)


def _parse_optional_datetime(payload: str | None) -> datetime | None:
    return None if payload is None else datetime.fromisoformat(payload)


def _record_from_row(row: sqlite3.Row) -> AnalysisRunRecord:
    return AnalysisRunRecord(
        run_id=row["run_id"],
        status=row["status"],
        version=row["version"],
        request_checksum=row["request_checksum"],
        source_document_checksum=row["source_document_checksum"],
        request_payload=json.loads(row["request_json"]),
        diagnosis_payload=_load_optional(row["diagnosis_json"]),
        rewrite_payload=_load_optional(row["rewrite_json"]),
        dashboard_payload=_load_optional(row["dashboard_json"]),
        error=row["error"],
        current_attempt_id=row["current_attempt_id"],
        current_worker_id=row["current_worker_id"],
        lease_expires_at=_parse_optional_datetime(row["lease_expires_at"]),
        recovery_count=row["recovery_count"],
        max_recovery_attempts=row["max_recovery_attempts"],
        terminal_reason=row["terminal_reason"],
        external_api_calls=row["external_api_calls"],
        product_total_score=None,
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _attempt_from_row(row: sqlite3.Row) -> AnalysisAttemptRecord:
    return AnalysisAttemptRecord(
        attempt_id=row["attempt_id"],
        run_id=row["run_id"],
        attempt_number=row["attempt_number"],
        worker_id=row["worker_id"],
        fencing_token=row["fencing_token"],
        status=row["status"],
        claimed_at=datetime.fromisoformat(row["claimed_at"]),
        lease_expires_at=datetime.fromisoformat(row["lease_expires_at"]),
        last_heartbeat_at=datetime.fromisoformat(row["last_heartbeat_at"]),
        finished_at=_parse_optional_datetime(row["finished_at"]),
        outcome=row["outcome"],
        error_class=row["error_class"],
        error_message=row["error_message"],
        previous_attempt_id=row["previous_attempt_id"],
        provenance=row["provenance"],
    )


def _audit_from_row(row: sqlite3.Row) -> RunAuditEvent:
    return RunAuditEvent(
        event_id=row["event_id"],
        run_id=row["run_id"],
        event_type=row["event_type"],
        actor_id=row["actor_id"],
        reason=row["reason"],
        provenance=row["provenance"],
        from_status=row["from_status"],
        to_status=row["to_status"],
        run_version=row["run_version"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )
