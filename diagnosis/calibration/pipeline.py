"""Stable offline CLI for a frozen Phase 5B trial manifest."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from diagnosis.calibration.engine import Phase5BCalibrator
from diagnosis.calibration.html import render_calibration_html
from diagnosis.calibration.loader import load_trial
from diagnosis.calibration.repository import CalibrationRepository
from diagnosis.evaluation.offline import OfflineBoundary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate and audit one Phase 5B trial offline")
    parser.add_argument("manifest", type=Path, help="frozen Phase 5B trial JSON")
    parser.add_argument(
        "--source-root",
        type=Path,
        required=True,
        help="authorized root containing the source artifacts declared by the manifest",
    )
    parser.add_argument(
        "--format",
        choices=("json", "html"),
        default="json",
        help="safe report output format",
    )
    parser.add_argument(
        "--database",
        type=Path,
        help="optional local SQLite path for append-only trial/report persistence",
    )
    args = parser.parse_args(argv)

    boundary = OfflineBoundary()
    with boundary:
        trial = load_trial(args.manifest, source_root=args.source_root)
        report = Phase5BCalibrator(
            trial,
            source_artifacts_verified=True,
            external_api_calls=boundary.external_call_attempts,
        ).build_report()
        if args.database is not None:
            with CalibrationRepository(args.database) as repository:
                repository.save_trial(trial)
                repository.save_report(report)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.format == "html":
        print(render_calibration_html(report))
    else:
        print(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
