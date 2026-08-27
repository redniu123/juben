"""Load and validate versioned codebooks without optional dependencies."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CodebookDimension(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    channel: Literal["comprehension", "experience", "guardrail"]
    label: str
    operational_definition: str
    positive_examples: list[str] = Field(min_length=1)
    boundary_examples: list[str] = Field(min_length=1)
    negative_examples: list[str] = Field(min_length=1)
    observable_evidence: list[str] = Field(min_length=1)
    cannot_infer: list[str] = Field(min_length=1)
    applicable_genres: list[str] = Field(min_length=1)
    failure_conditions: list[str] = Field(min_length=1)
    distinguish_from_nearby_labels: list[str] = Field(min_length=1)


class EvidenceGradeDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    permits_causal_result: bool
    description: str


class Codebook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    status: Literal["draft_for_expert_pilot"]
    score_policy: Literal["disabled_until_calibrated"]
    genre_profile_status: Literal["expert_heuristic"]
    dimensions: list[CodebookDimension] = Field(min_length=1)
    evidence_grades: dict[str, EvidenceGradeDefinition]


def load_codebook(version: str = "0.1") -> Codebook:
    """Load a bundled immutable codebook revision by semantic version."""

    normalized = version.removeprefix("v").replace(".", "_")
    path = Path(__file__).with_name("data") / f"v{normalized}.json"
    if not path.is_file():
        raise ValueError(f"unsupported codebook version: {version}")
    return Codebook.model_validate_json(path.read_text(encoding="utf-8"))
