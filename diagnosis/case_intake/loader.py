"""Authorized local-file loader with immutable content verification."""

from __future__ import annotations

import hashlib
from pathlib import Path
from collections.abc import Mapping

from diagnosis.case_intake.models import CaseCard


def default_authorized_roots() -> dict[str, Path]:
    """Return the two exact business roots authorized for this Phase 5A intake."""

    workspace = Path(__file__).resolve().parents[3]
    return {
        "case_one": workspace / "抖音案例" / "案例一",
        "case_two": workspace / "抖音案例" / "案例二",
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_authorized_artifact(root: Path, relative_path: str) -> Path:
    candidate = Path(relative_path)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError("artifact path must remain within its authorized root")
    resolved_root = root.resolve(strict=True)
    resolved = (resolved_root / candidate).resolve(strict=True)
    if not resolved.is_relative_to(resolved_root):
        raise ValueError("artifact path escaped its authorized root")
    if not resolved.is_file():
        raise ValueError(f"authorized artifact is not a file: {relative_path}")
    return resolved


def load_case_card(
    path: str | Path,
    *,
    authorized_roots: Mapping[str, Path] | None = None,
) -> CaseCard:
    """Load one frozen card and verify both its canonical payload and local sources."""

    card = CaseCard.model_validate_json(Path(path).read_text(encoding="utf-8"))
    if not card.verify_content_checksum():
        raise ValueError(f"{card.case_id}: content checksum mismatch")
    if not card.verify_source_bundle_hash():
        raise ValueError(f"{card.case_id}: source bundle hash mismatch")
    roots = dict(authorized_roots or default_authorized_roots())
    required_root_id = card.authorization.scope_root_id
    if required_root_id not in roots:
        raise ValueError(f"{card.case_id}: missing authorized root {required_root_id}")
    root = Path(roots[required_root_id])
    for artifact in card.artifacts:
        if artifact.root_id != required_root_id:
            raise ValueError(f"{card.case_id}: artifact references a different authorized root")
        resolved = _resolve_authorized_artifact(root, artifact.relative_path)
        if resolved.stat().st_size != artifact.byte_size:
            raise ValueError(f"{card.case_id}:{artifact.id}: artifact size mismatch")
        if _sha256_file(resolved) != artifact.sha256:
            raise ValueError(f"{card.case_id}:{artifact.id}: artifact hash mismatch")
    return card
