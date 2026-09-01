"""Load and hash-verify one frozen Phase 5B trial inside an authorized root."""

from __future__ import annotations

import hashlib
import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path

from diagnosis.calibration.models import Phase5BTrial


METRIC_EXPORT_COLUMNS = (
    "observation_id",
    "metric_id",
    "value",
    "sample_size",
    "numerator",
    "denominator",
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_within(root: Path, relative_path: str) -> Path:
    root_resolved = root.resolve(strict=True)
    target = (root_resolved / relative_path).resolve(strict=True)
    try:
        target.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError("source artifact escaped the authorized root") from exc
    if not target.is_file():
        raise ValueError(f"source artifact is not a regular file: {relative_path}")
    return target


def _decimal(value: str, *, artifact_id: str, row: int, column: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(
            f"metric provenance mismatch: {artifact_id} row {row} has invalid {column}"
        ) from exc


def verify_metric_provenance(trial: Phase5BTrial, artifact_paths: dict[str, Path]) -> None:
    """Reconcile every manifest metric with one exact row in a hashed CSV export."""

    exported_rows: dict[tuple[str, int], dict[str, str]] = {}
    for artifact in trial.source_artifacts:
        if artifact.kind != "metric_export_csv":
            continue
        path = artifact_paths[artifact.artifact_id]
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if tuple(reader.fieldnames or ()) != METRIC_EXPORT_COLUMNS:
                raise ValueError(
                    f"metric provenance mismatch: {artifact.artifact_id} has unexpected columns"
                )
            for row_number, row in enumerate(reader, start=2):
                exported_rows[(artifact.artifact_id, row_number)] = row

    referenced_rows: set[tuple[str, int]] = set()
    for observation in trial.observations:
        for metric in observation.metric_values:
            locator = (metric.source_artifact_id, metric.source_row)
            row = exported_rows.get(locator)
            if row is None:
                raise ValueError(
                    f"metric provenance mismatch: missing {metric.source_artifact_id} "
                    f"row {metric.source_row}"
                )
            referenced_rows.add(locator)
            expected_strings = {
                "observation_id": observation.observation_id,
                "metric_id": metric.metric_id,
                "sample_size": str(metric.sample_size),
                "numerator": "" if metric.numerator is None else str(metric.numerator),
                "denominator": "" if metric.denominator is None else str(metric.denominator),
            }
            for column, expected in expected_strings.items():
                if row[column] != expected:
                    raise ValueError(
                        f"metric provenance mismatch: {metric.source_artifact_id} row "
                        f"{metric.source_row} column {column}"
                    )
            if _decimal(
                row["value"],
                artifact_id=metric.source_artifact_id,
                row=metric.source_row,
                column="value",
            ) != Decimal(str(metric.value)):
                raise ValueError(
                    f"metric provenance mismatch: {metric.source_artifact_id} row "
                    f"{metric.source_row} column value"
                )
    unreferenced = sorted(set(exported_rows) - referenced_rows)
    if unreferenced:
        raise ValueError(f"metric provenance mismatch: unreferenced CSV rows: {unreferenced}")


def load_trial(path: str | Path, *, source_root: str | Path) -> Phase5BTrial:
    manifest_path = Path(path)
    trial = Phase5BTrial.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    if not trial.verify_source_bundle_hash():
        raise ValueError("Phase 5B source bundle hash mismatch")
    if not trial.verify_content_checksum():
        raise ValueError("Phase 5B content checksum mismatch")

    root = Path(source_root)
    artifact_paths = {}
    for artifact in trial.source_artifacts:
        artifact_path = _resolve_within(root, artifact.relative_path)
        artifact_paths[artifact.artifact_id] = artifact_path
        if artifact_path.stat().st_size != artifact.byte_size:
            raise ValueError(f"artifact size mismatch: {artifact.artifact_id}")
        if _sha256_file(artifact_path) != artifact.sha256:
            raise ValueError(f"artifact hash mismatch: {artifact.artifact_id}")
    verify_metric_provenance(trial, artifact_paths)
    return trial
