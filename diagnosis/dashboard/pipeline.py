"""CLI for producing a Phase 4 dashboard snapshot as stable JSON."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from diagnosis.dashboard.models import ModelEvaluationRun
from diagnosis.dashboard.html import render_dashboard_html
from diagnosis.dashboard.projector import DashboardProjector
from diagnosis.evaluation.harness import EvaluationHarness, load_fixture
from diagnosis.mvp import DeterministicDiagnosticMVP
from diagnosis.rewriting import DeterministicRewriteLoop
from diagnosis.rewriting.pipeline import load_request


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the offline Phase 4 dashboard snapshot")
    parser.add_argument("request", type=Path, help="Phase 3 rewrite request JSON")
    parser.add_argument("--evaluation-fixture", type=Path)
    parser.add_argument("--format", choices=("json", "html"), default="json")
    args = parser.parse_args()

    request = load_request(args.request)
    diagnosis = DeterministicDiagnosticMVP().analyze(request.source_document)
    rewrite = DeterministicRewriteLoop().run(request)
    evaluation_runs: list[ModelEvaluationRun] = []
    if args.evaluation_fixture:
        fixture = load_fixture(args.evaluation_fixture)
        evaluation_runs.append(
            ModelEvaluationRun(
                model_version=diagnosis.ruleset_version,
                fixture_version=fixture.fixture_version,
                split=fixture.split,
                frozen=fixture.frozen,
                report=EvaluationHarness().evaluate(fixture.cases),
            )
        )
    snapshot = DashboardProjector().build(
        document=request.source_document,
        diagnosis=diagnosis,
        rewrite=rewrite,
        evaluation_runs=evaluation_runs,
    )
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.format == "html":
        print(render_dashboard_html(snapshot))
    else:
        print(json.dumps(snapshot.model_dump(mode="json"), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
