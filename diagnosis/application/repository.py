"""SQLite persistence for analysis runs with optimistic concurrency."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from threading import RLock
from typing import Any

from diagnosis.application.models import AnalysisRunRecord, RunStatus


class RunNotFoundError(KeyError):
    pass


class RunConflictError(RuntimeError):
    pass


class InvalidRunTransitionError(RuntimeError):
    pass


_ALLOWED_TRANSITIONS = {
    RunStatus.QUEUED: {RunStatus.RUNNING},
    RunStatus.RUNNING: {RunStatus.COMPLETED, RunStatus.FAILED},
    RunStatus.COMPLETED: set(),
    RunStatus.FAILED: set(),
}


class SQLiteRunRepository:
    """Own one connection so ``:memory:`` behaves consistently in tests."""

    def __init__(self, database_path: str | Path = "diagnosis_runs.sqlite3") -> None:
        self.database_path = str(database_path)
        self._lock = RLock()
        self._connection = sqlite3.connect(self.database_path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._initialize()

    def _initialize(self) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS diagnosis_analysis_runs (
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
                    external_api_calls INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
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
    ) -> AnalysisRunRecord:
        payload = _dump_json(request_payload)
        timestamp = created_at.isoformat()
        with self._lock, self._connection:
            try:
                self._connection.execute(
                    """
                    INSERT INTO diagnosis_analysis_runs (
                        run_id, status, version, request_checksum,
                        source_document_checksum, request_json, created_at, updated_at
                    ) VALUES (?, ?, 1, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        RunStatus.QUEUED.value,
                        request_checksum,
                        source_document_checksum,
                        payload,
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

    def claim_next_queued(self, *, updated_at: datetime) -> AnalysisRunRecord | None:
        """Atomically claim the oldest queued run for one offline worker.

        ``BEGIN IMMEDIATE`` serializes claimers across separate SQLite
        connections. The status/version predicate remains as a defensive
        optimistic check and makes duplicate execution fail closed.
        """
        with self._lock:
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                row = self._connection.execute(
                    """
                    SELECT run_id, version
                    FROM diagnosis_analysis_runs
                    WHERE status = ?
                    ORDER BY created_at ASC, run_id ASC
                    LIMIT 1
                    """,
                    (RunStatus.QUEUED.value,),
                ).fetchone()
                if row is None:
                    self._connection.commit()
                    return None
                cursor = self._connection.execute(
                    """
                    UPDATE diagnosis_analysis_runs
                    SET status = ?, version = version + 1, updated_at = ?
                    WHERE run_id = ? AND status = ? AND version = ?
                    """,
                    (
                        RunStatus.RUNNING.value,
                        updated_at.isoformat(),
                        row["run_id"],
                        RunStatus.QUEUED.value,
                        row["version"],
                    ),
                )
                if cursor.rowcount != 1:
                    raise RunConflictError(
                        f"concurrent claim detected for analysis run {row['run_id']}"
                    )
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise
        return self.get(row["run_id"])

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
        with self._lock, self._connection:
            current = self.get(run_id)
            if current.version != expected_version:
                raise RunConflictError(
                    f"analysis run {run_id} is at version {current.version}, expected {expected_version}"
                )
            if status not in _ALLOWED_TRANSITIONS[current.status]:
                raise InvalidRunTransitionError(
                    f"cannot transition analysis run from {current.status.value} to {status.value}"
                )
            cursor = self._connection.execute(
                """
                UPDATE diagnosis_analysis_runs
                SET status = ?, version = version + 1, updated_at = ?,
                    diagnosis_json = COALESCE(?, diagnosis_json),
                    rewrite_json = COALESCE(?, rewrite_json),
                    dashboard_json = COALESCE(?, dashboard_json),
                    error = ?, external_api_calls = ?
                WHERE run_id = ? AND version = ?
                """,
                (
                    status.value,
                    updated_at.isoformat(),
                    _dump_optional(diagnosis_payload),
                    _dump_optional(rewrite_payload),
                    _dump_optional(dashboard_payload),
                    error,
                    external_api_calls,
                    run_id,
                    expected_version,
                ),
            )
            if cursor.rowcount != 1:
                raise RunConflictError(f"concurrent update detected for analysis run {run_id}")
        return self.get(run_id)


def _dump_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _dump_optional(payload: dict[str, Any] | None) -> str | None:
    return None if payload is None else _dump_json(payload)


def _load_optional(payload: str | None) -> dict[str, Any] | None:
    return None if payload is None else json.loads(payload)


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
        external_api_calls=row["external_api_calls"],
        product_total_score=None,
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )
