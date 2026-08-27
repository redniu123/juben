"""Offline worker for restart-persistent queued diagnosis runs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from diagnosis.application.models import DEFAULT_MAX_RECOVERY_ATTEMPTS
from diagnosis.application.repository import SQLiteRunRepository
from diagnosis.application.service import (
    DEFAULT_LEASE_SECONDS,
    AnalysisRunExecutionError,
    DiagnosisApplicationService,
    OfflineRunWorker,
)


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def _non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be zero or greater")
    return parsed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Process one queued Diagnosis V3 run")
    parser.add_argument(
        "--database",
        type=Path,
        default=Path("diagnosis_runs.sqlite3"),
        help="SQLite run database (default: diagnosis_runs.sqlite3)",
    )
    parser.add_argument("--worker-id", help="Stable worker process identifier")
    parser.add_argument(
        "--lease-seconds",
        type=_positive_int,
        default=DEFAULT_LEASE_SECONDS,
        help=f"Lease duration in seconds (default: {DEFAULT_LEASE_SECONDS})",
    )
    parser.add_argument(
        "--max-recovery-attempts",
        type=_non_negative_int,
        default=DEFAULT_MAX_RECOVERY_ATTEMPTS,
        help=(
            "Maximum expired-lease recoveries; applied on first claim "
            f"(default: {DEFAULT_MAX_RECOVERY_ATTEMPTS})"
        ),
    )
    args = parser.parse_args(argv)

    repository = SQLiteRunRepository(args.database)
    try:
        service = DiagnosisApplicationService(repository)
        worker = OfflineRunWorker(
            service,
            worker_id=args.worker_id,
            lease_seconds=args.lease_seconds,
            max_recovery_attempts=args.max_recovery_attempts,
        )
        exit_code = 0
        try:
            summary = worker.run_once()
        except AnalysisRunExecutionError as exc:
            summary = service.get_run(exc.run_id)
            exit_code = 1
        if summary is None:
            payload = {"processed": False, "run": None}
        else:
            assert worker.last_claim is not None
            attempt = repository.get_attempt(worker.last_claim.attempt.attempt_id)
            payload = {
                "processed": True,
                "disposition": summary.status.value,
                "run": summary.model_dump(mode="json"),
                "attempt": attempt.model_dump(mode="json"),
            }
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        return exit_code
    finally:
        repository.close()


if __name__ == "__main__":
    raise SystemExit(main())
