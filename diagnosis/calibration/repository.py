"""Append-only SQLite persistence for frozen Phase 5B trials and reports."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from diagnosis.calibration.models import CalibrationReport, Phase5BTrial


class TrialConflict(RuntimeError):
    """Raised when a trial id is reused for different frozen content."""


class ReportConflict(RuntimeError):
    """Raised when an immutable report would be overwritten."""


def _canonical_json(model: Phase5BTrial | CalibrationReport) -> str:
    return json.dumps(
        model.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


class CalibrationRepository:
    """Persist immutable trial manifests and their safe reports locally."""

    def __init__(self, database: str | Path) -> None:
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(self.database)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._migrate()

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "CalibrationRepository":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> bool:  # noqa: ANN001
        self.close()
        return False

    def _migrate(self) -> None:
        with self._connection:
            self._connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS phase5b_trials (
                    trial_id TEXT PRIMARY KEY,
                    schema_version TEXT NOT NULL,
                    dataset_kind TEXT NOT NULL,
                    content_checksum TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    manifest_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS phase5b_reports (
                    trial_id TEXT PRIMARY KEY,
                    schema_version TEXT NOT NULL,
                    generated_from_checksum TEXT NOT NULL,
                    report_sha256 TEXT NOT NULL UNIQUE,
                    report_json TEXT NOT NULL,
                    FOREIGN KEY (trial_id) REFERENCES phase5b_trials(trial_id)
                        ON UPDATE RESTRICT ON DELETE RESTRICT
                );

                CREATE INDEX IF NOT EXISTS idx_phase5b_trials_checksum
                    ON phase5b_trials(content_checksum);
                CREATE INDEX IF NOT EXISTS idx_phase5b_reports_input_checksum
                    ON phase5b_reports(generated_from_checksum);
                """
            )

    def save_trial(self, trial: Phase5BTrial) -> Phase5BTrial:
        if not trial.verify_content_checksum() or not trial.verify_source_bundle_hash():
            raise ValueError("cannot persist a Phase 5B trial with invalid checksums")
        canonical = _canonical_json(trial)
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            existing = self._connection.execute(
                "SELECT content_checksum, manifest_json FROM phase5b_trials WHERE trial_id = ?",
                (trial.trial_id,),
            ).fetchone()
            if existing is not None:
                if (
                    existing["content_checksum"] != trial.content_checksum
                    or existing["manifest_json"] != canonical
                ):
                    raise TrialConflict(
                        f"trial_id {trial.trial_id!r} already belongs to different frozen content"
                    )
                self._connection.commit()
                return trial.model_copy(deep=True)
            self._connection.execute(
                """
                INSERT INTO phase5b_trials (
                    trial_id, schema_version, dataset_kind, content_checksum,
                    created_at, manifest_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    trial.trial_id,
                    trial.schema_version,
                    trial.dataset_kind.value,
                    trial.content_checksum,
                    trial.created_at.isoformat(),
                    canonical,
                ),
            )
            self._connection.commit()
        except Exception:
            self._connection.rollback()
            raise
        return trial.model_copy(deep=True)

    def save_report(self, report: CalibrationReport) -> CalibrationReport:
        canonical = _canonical_json(report)
        report_sha256 = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            trial = self._connection.execute(
                "SELECT content_checksum FROM phase5b_trials WHERE trial_id = ?",
                (report.trial_id,),
            ).fetchone()
            if trial is None:
                raise KeyError(f"unknown Phase 5B trial: {report.trial_id}")
            if trial["content_checksum"] != report.generated_from_checksum:
                raise ValueError("report input checksum does not match the saved trial")
            existing = self._connection.execute(
                "SELECT report_sha256, report_json FROM phase5b_reports WHERE trial_id = ?",
                (report.trial_id,),
            ).fetchone()
            if existing is not None:
                if existing["report_sha256"] != report_sha256 or existing["report_json"] != canonical:
                    raise ReportConflict(
                        f"trial_id {report.trial_id!r} already has a different immutable report"
                    )
                self._connection.commit()
                return report.model_copy(deep=True)
            self._connection.execute(
                """
                INSERT INTO phase5b_reports (
                    trial_id, schema_version, generated_from_checksum,
                    report_sha256, report_json
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    report.trial_id,
                    report.schema_version,
                    report.generated_from_checksum,
                    report_sha256,
                    canonical,
                ),
            )
            self._connection.commit()
        except Exception:
            self._connection.rollback()
            raise
        return report.model_copy(deep=True)

    def get_trial(self, trial_id: str) -> Phase5BTrial:
        row = self._connection.execute(
            "SELECT manifest_json FROM phase5b_trials WHERE trial_id = ?",
            (trial_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown Phase 5B trial: {trial_id}")
        return Phase5BTrial.model_validate_json(row["manifest_json"])

    def get_report(self, trial_id: str) -> CalibrationReport:
        row = self._connection.execute(
            "SELECT report_json FROM phase5b_reports WHERE trial_id = ?",
            (trial_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown Phase 5B report: {trial_id}")
        return CalibrationReport.model_validate_json(row["report_json"])
