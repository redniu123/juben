"""Stable offline CLI for Phase 5A Case Card intake and candidate learning."""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import json
import sys
from pathlib import Path

from diagnosis.case_intake.registry import CaseIntakeRegistry


def main(
    argv: Sequence[str] | None = None,
    *,
    authorized_roots: Mapping[str, Path] | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="Load frozen Phase 5A Case Cards offline")
    parser.add_argument("cards", type=Path, help="directory containing frozen Case Card JSON files")
    args = parser.parse_args(argv)
    registry = CaseIntakeRegistry.load_directory(
        args.cards,
        authorized_roots=authorized_roots,
    )
    report = registry.build_learning_report()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
