"""Finalize a Phase 5B draft from local source bytes without uploading data."""

from __future__ import annotations

import argparse
import copy
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from diagnosis.calibration.loader import _resolve_within, _sha256_file, verify_metric_provenance
from diagnosis.calibration.models import Phase5BTrial
from diagnosis.evaluation.offline import OfflineBoundary


class DraftSourceArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,95}$")
    relative_path: str = Field(min_length=1)
    kind: Literal["metric_export_csv", "supporting_evidence"]


def finalize_trial_payload(
    payload: Mapping[str, object],
    *,
    source_root: str | Path,
) -> Phase5BTrial:
    """Hash source artifacts and return a fully validated frozen submission."""

    draft = copy.deepcopy(dict(payload))
    if draft.get("status") != "draft_submission":
        raise ValueError("Phase 5B preparation requires status=draft_submission")
    if "source_bundle_hash" in draft or "content_checksum" in draft:
        raise ValueError("a draft must not predeclare source_bundle_hash or content_checksum")
    raw_artifacts = draft.get("source_artifacts")
    if not isinstance(raw_artifacts, list) or not raw_artifacts:
        raise ValueError("a draft requires at least one source artifact")

    source_artifacts = []
    artifact_paths: dict[str, Path] = {}
    for raw_artifact in raw_artifacts:
        artifact = DraftSourceArtifact.model_validate(raw_artifact)
        path = _resolve_within(Path(source_root), artifact.relative_path)
        artifact_paths[artifact.artifact_id] = path
        source_artifacts.append(
            {
                "artifact_id": artifact.artifact_id,
                "relative_path": artifact.relative_path,
                "kind": artifact.kind,
                "byte_size": path.stat().st_size,
                "sha256": _sha256_file(path),
            }
        )
    draft["status"] = "frozen_submission"
    draft["source_artifacts"] = source_artifacts
    draft["source_bundle_hash"] = "0" * 64
    draft["content_checksum"] = "0" * 64
    trial = Phase5BTrial.model_validate(draft)
    draft["source_bundle_hash"] = trial.computed_source_bundle_hash()
    trial = Phase5BTrial.model_validate(draft)
    draft["content_checksum"] = trial.computed_content_checksum()
    trial = Phase5BTrial.model_validate(draft)
    verify_metric_provenance(trial, artifact_paths)
    return trial


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Finalize a Phase 5B draft manifest from authorized local source files"
    )
    parser.add_argument("draft", type=Path, help="draft JSON with status=draft_submission")
    parser.add_argument("--source-root", type=Path, required=True, help="authorized source root")
    args = parser.parse_args(argv)

    boundary = OfflineBoundary()
    with boundary:
        payload = json.loads(args.draft.read_text(encoding="utf-8"))
        trial = finalize_trial_payload(payload, source_root=args.source_root)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(trial.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
