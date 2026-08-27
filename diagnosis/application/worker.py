"""Offline worker for restart-persistent queued diagnosis runs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from diagnosis.application.repository import SQLiteRunRepository
from diagnosis.application.service import DiagnosisApplicationService, OfflineRunWorker


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Process one queued Diagnosis V3 run")
    parser.add_argument(
        "--database",
        type=Path,
        default=Path("diagnosis_runs.sqlite3"),
        help="SQLite run database (default: diagnosis_runs.sqlite3)",
    )
    args = parser.parse_args(argv)

    repository = SQLiteRunRepository(args.database)
    try:
        summary = OfflineRunWorker(DiagnosisApplicationService(repository)).run_once()
        payload = {
            "processed": summary is not None,
            "run": None if summary is None else summary.model_dump(mode="json"),
        }
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        return 0
    finally:
        repository.close()


if __name__ == "__main__":
    raise SystemExit(main())
