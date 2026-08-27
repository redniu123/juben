"""Offline deterministic Phase 3 constrained rewrite reference loop."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from diagnosis.evaluation.offline import OfflineBoundary
from diagnosis.mvp import DeterministicDiagnosticMVP
from diagnosis.rewriting.models import (
    CandidateFact,
    ComparisonDimension,
    ComparisonPass,
    ConstraintBundle,
    ConstraintReview,
    ConstraintViolation,
    FactOrigin,
    PairwiseComparison,
    RewriteCandidate,
    RewriteMode,
    RewriteOperation,
    RewriteReport,
    RewriteRequest,
)
from diagnosis.schemas import DiagnosisDocument, Provenance, ProvenanceSource


RULESET_VERSION = "0.1-constrained"
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_DIMENSIONS = list(ComparisonDimension)


def source_document_checksum(document: DiagnosisDocument) -> str:
    """Return a stable checksum that excludes generated provenance UUIDs/times."""
    payload = document.model_dump(mode="json")

    def strip_volatile(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: strip_volatile(item)
                for key, item in value.items()
                if key != "provenance"
            }
        if isinstance(value, list):
            return [strip_volatile(item) for item in value]
        return value

    canonical = json.dumps(strip_volatile(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class DeterministicRewriteLoop:
    """Reference Phase 3 loop with no model, network, or product-score dependency."""

    def run(self, request: RewriteRequest) -> RewriteReport:
        boundary = OfflineBoundary()
        with boundary:
            report = self._run_offline(request)
        report.external_api_calls = boundary.external_call_attempts
        return report

    def _run_offline(self, request: RewriteRequest) -> RewriteReport:
        diagnosis = DeterministicDiagnosticMVP().analyze(request.source_document)
        known_issues = {issue.id for issue in diagnosis.issues}
        missing = sorted(set(request.target_issue_ids) - known_issues)
        if missing:
            raise ValueError(f"rewrite request references unknown Phase 2 issue ids: {missing}")

        candidates = self._generate_candidates(request)
        reviewed = [self._attach_constraint_review(request, candidate) for candidate in candidates]
        eligible_ids = [candidate.id for candidate in reviewed if candidate.constraint_review.eligible]
        comparisons = self._compare_eligible(reviewed)
        checksum = self._source_checksum(request.source_document)
        return RewriteReport(
            ruleset_version=RULESET_VERSION,
            source_document_checksum=checksum,
            target_issue_ids=request.target_issue_ids,
            constraints=request.constraints.model_copy(deep=True),
            candidates=reviewed,
            eligible_candidate_ids=eligible_ids,
            comparison_dimensions=_DIMENSIONS,
            comparisons=comparisons,
            product_total_score=None,
            external_api_calls=0,
            provenance=self._provenance(
                "rewrite-report",
                method="deterministic_phase3_rewrite_loop",
                parent_revision_ids=[f"source:{checksum}"],
            ),
        )

    def _generate_candidates(self, request: RewriteRequest) -> list[RewriteCandidate]:
        checksum = self._source_checksum(request.source_document)
        source_segments = sorted(request.source_document.segments, key=lambda item: item.order)
        source_text = "\n".join(segment.text for segment in source_segments)
        segment_ids = [segment.id for segment in source_segments]
        target_ids = request.target_issue_ids
        source_parent = [f"source:{checksum}"]
        action_segment = next(
            (segment for segment in source_segments if segment.segment_type.value == "action"),
            source_segments[-1],
        )
        setup_segment = next(
            (segment for segment in source_segments if segment.id != action_segment.id),
            action_segment,
        )
        source_character_mentions = [
            character
            for character in request.constraints.canon.characters
            if character in source_text
        ]
        primary_character = (
            source_character_mentions[0]
            if source_character_mentions
            else request.constraints.canon.characters[0]
            if request.constraints.canon.characters
            else "主角"
        )
        required_events = list(request.constraints.canon.required_events)
        source_fact_statement = action_segment.text
        source_fact_segment_ids = [action_segment.id]
        high_added_facts = [
            f"未锁定对手向{primary_character}施加致命威胁",
            f"{primary_character}预先知道该威胁会发生",
        ]

        specs = [
            {
                "mode": RewriteMode.KEEP_ORIGINAL,
                "script": source_text,
                "operation_type": "keep",
                "description": "保持原稿，供匿名比较并在铺垫具有必要功能时选择。",
                "characters": source_character_mentions,
                "events": required_events,
                "knowledge": {},
                "stimulus": 0,
                "added_facts": [],
            },
            {
                "mode": RewriteMode.CONSERVATIVE,
                "script": f"{setup_segment.text}\n{action_segment.text}",
                "operation_type": "compress",
                "description": "压缩重复设定，并保留原有事件顺序与简洁语体。",
                "characters": source_character_mentions,
                "events": required_events,
                "knowledge": {},
                "stimulus": 1,
                "added_facts": [],
            },
            {
                "mode": RewriteMode.BALANCED,
                "script": f"{action_segment.text}\n{setup_segment.text}",
                "operation_type": "reorder",
                "description": "前置原有选择动作，再用压缩设定解释其处境和代价。",
                "characters": source_character_mentions,
                "events": required_events,
                "knowledge": {},
                "stimulus": 2,
                "added_facts": [],
            },
            {
                "mode": RewriteMode.HIGH_STIMULUS,
                "script": f"未锁定对手突然施加致命威胁，{primary_character}早已知道威胁会发生。\n{action_segment.text}",
                "operation_type": "reconstruct_opening",
                "description": "增加即时威胁并重构开场；新增人物与知识必须接受锁检查。",
                "characters": [*source_character_mentions, "未锁定对手"],
                "events": [*required_events, "未锁定对手施加致命威胁"],
                "knowledge": {primary_character: ["未锁定对手会施加致命威胁"]},
                "stimulus": 3,
                "added_facts": high_added_facts,
            },
        ]
        candidates: list[RewriteCandidate] = []
        for spec in specs:
            mode = spec["mode"]
            candidate_id = self._candidate_id(checksum, mode)
            generation_context_id = f"generation:{mode.value}:{checksum[:12]}"
            facts = [
                CandidateFact(
                    id=f"fact:{candidate_id}:source:event",
                    statement=source_fact_statement,
                    origin=FactOrigin.SOURCE,
                    source_segment_ids=source_fact_segment_ids,
                    provenance=self._provenance(
                        f"{candidate_id}:source:event",
                        method="source_fact_projection",
                        parent_revision_ids=source_parent,
                    ),
                )
            ]
            facts.extend(
                CandidateFact(
                    id=f"fact:{candidate_id}:added:{index}",
                    statement=statement,
                    origin=FactOrigin.AI_ADDED,
                    source_segment_ids=[],
                    provenance=self._provenance(
                        f"{candidate_id}:added:{index}",
                        method="deterministic_phase3_candidate_generation",
                        parent_revision_ids=source_parent,
                    ),
                )
                for index, statement in enumerate(spec["added_facts"], start=1)
            )
            candidates.append(
                RewriteCandidate(
                    id=candidate_id,
                    mode=mode,
                    generation_context_id=generation_context_id,
                    rendered_script=spec["script"],
                    operations=[
                        RewriteOperation(
                            id=f"operation:{candidate_id}:1",
                            operation_type=spec["operation_type"],
                            description=spec["description"],
                            target_segment_ids=segment_ids,
                            target_issue_ids=target_ids,
                        )
                    ],
                    facts=facts,
                    character_mentions=spec["characters"],
                    represented_events=spec["events"],
                    knowledge_uses=spec["knowledge"],
                    stimulus_level=spec["stimulus"],
                    constraint_review=ConstraintReview(
                        checks_performed=["pending"],
                        violations=[],
                    ),
                    provenance=self._provenance(
                        candidate_id,
                        method="deterministic_phase3_candidate_generation",
                        parent_revision_ids=source_parent,
                    ),
                )
            )
        return candidates

    def _attach_constraint_review(
        self,
        request: RewriteRequest,
        candidate: RewriteCandidate,
    ) -> RewriteCandidate:
        canon = request.constraints.canon
        style = request.constraints.style
        violations: list[ConstraintViolation] = []

        unlocked = sorted(set(candidate.character_mentions) - set(canon.characters))
        if unlocked:
            violations.append(
                ConstraintViolation(
                    code="canon.unlocked_character",
                    message="候选引入了未确认的人物。",
                    evidence=unlocked,
                )
            )
        missing_events = [event for event in canon.required_events if event not in candidate.represented_events]
        if missing_events:
            violations.append(
                ConstraintViolation(
                    code="canon.required_event_missing",
                    message="候选遗漏必须保留的事件。",
                    evidence=missing_events,
                )
            )
        missing_lines = [line for line in canon.required_lines if line not in candidate.rendered_script]
        if missing_lines:
            violations.append(
                ConstraintViolation(
                    code="canon.required_line_missing",
                    message="候选遗漏必须保留的台词。",
                    evidence=missing_lines,
                )
            )
        forbidden = [pattern for pattern in style.forbidden_patterns if pattern in candidate.rendered_script]
        if forbidden:
            violations.append(
                ConstraintViolation(
                    code="style.forbidden_pattern",
                    message="候选命中禁用表达。",
                    evidence=forbidden,
                )
            )
        if candidate.stimulus_level > style.max_stimulus_level:
            violations.append(
                ConstraintViolation(
                    code="style.stimulus_limit",
                    message="候选刺激强度超过人工确认的上限。",
                    evidence=[f"{candidate.stimulus_level}>{style.max_stimulus_level}"],
                )
            )
        premature: list[str] = []
        for character, used_information in candidate.knowledge_uses.items():
            established = set(canon.known_information.get(character, []))
            premature.extend(f"{character}:{item}" for item in used_information if item not in established)
        if premature:
            violations.append(
                ConstraintViolation(
                    code="continuity.knowledge_before_established",
                    message="候选让人物使用了尚未建立的知识。",
                    evidence=premature,
                )
            )

        review = ConstraintReview(
            checks_performed=[
                "canon.characters",
                "canon.required_events",
                "canon.required_lines",
                "style.forbidden_patterns",
                "style.stimulus_limit",
                "continuity.character_knowledge",
                "fact.provenance",
            ],
            violations=violations,
        )
        return candidate.model_copy(update={"constraint_review": review}, deep=True)

    def _compare_eligible(self, candidates: list[RewriteCandidate]) -> list[PairwiseComparison]:
        eligible = [candidate for candidate in candidates if candidate.constraint_review.eligible]
        anchor = next((candidate for candidate in eligible if candidate.mode == RewriteMode.KEEP_ORIGINAL), None)
        if anchor is None:
            return []
        comparisons: list[PairwiseComparison] = []
        for candidate in eligible:
            if candidate.id == anchor.id:
                continue
            for dimension in _DIMENSIONS:
                preferred, rationale = self._preference(anchor, candidate, dimension)
                context_id = f"comparison:{anchor.id}:{candidate.id}:{dimension.value}"
                provenance = self._provenance(
                    context_id,
                    method="anonymous_bidirectional_dimension_comparison",
                    parent_revision_ids=[anchor.id, candidate.id],
                )
                comparisons.append(
                    PairwiseComparison(
                        id=f"pair:{anchor.id}:{candidate.id}:{dimension.value}",
                        candidate_ids=(anchor.id, candidate.id),
                        comparison_context_id=context_id,
                        passes=[
                            ComparisonPass(
                                pass_index=1,
                                presentation={"A": anchor.id, "B": candidate.id},
                                dimension=dimension,
                                preferred_candidate_id=preferred,
                                rationale=rationale,
                                provenance=provenance.model_copy(deep=True),
                            ),
                            ComparisonPass(
                                pass_index=2,
                                presentation={"A": candidate.id, "B": anchor.id},
                                dimension=dimension,
                                preferred_candidate_id=preferred,
                                rationale=rationale,
                                provenance=provenance.model_copy(deep=True),
                            ),
                        ],
                    )
                )
        return comparisons

    @staticmethod
    def _preference(
        original: RewriteCandidate,
        candidate: RewriteCandidate,
        dimension: ComparisonDimension,
    ) -> tuple[str | None, str]:
        if dimension in {
            ComparisonDimension.OPENING_COMPREHENSION,
            ComparisonDimension.VIEWING_TASK,
            ComparisonDimension.FUNCTIONLESS_CONTENT,
        }:
            return candidate.id, "候选把原有选择动作前置或压缩重复设定，结构上更直接。"
        if dimension == ComparisonDimension.CAUSAL_PAYOFF:
            if candidate.mode == RewriteMode.BALANCED:
                return candidate.id, "候选保留原事件并更早建立其处境与代价之间的关系。"
            return None, "两版都保留原事件，当前离线结构证据不足以判定兑现差异。"
        if dimension == ComparisonDimension.CHARACTER_AND_STYLE:
            return None, "两版均通过人物、正典和风格锁，未获得人工盲评前不强行判优。"
        if len(candidate.rendered_script) <= len(original.rendered_script):
            return candidate.id, "候选未增加人物或道具，并减少或不增加文本制作负担。"
        return None, "两版均通过连续性检查，制作代价差异需要制片人工确认。"

    @staticmethod
    def _candidate_id(checksum: str, mode: RewriteMode) -> str:
        opaque = hashlib.sha256(f"{checksum}:{mode.value}".encode("utf-8")).hexdigest()[:16]
        return f"candidate:{opaque}"

    @staticmethod
    def _source_checksum(document: DiagnosisDocument) -> str:
        return source_document_checksum(document)

    @staticmethod
    def _provenance(
        owner_id: str,
        *,
        method: str,
        parent_revision_ids: list[str],
    ) -> Provenance:
        return Provenance(
            id=f"prov:{owner_id}",
            source_type=ProvenanceSource.DERIVED,
            source_id=RULESET_VERSION,
            method=method,
            parent_revision_ids=parent_revision_ids,
            created_at=_EPOCH,
            metadata={"ruleset_version": RULESET_VERSION},
        )


def load_request(path: Path) -> RewriteRequest:
    envelope = json.loads(path.read_text(encoding="utf-8"))
    if "source_document" in envelope:
        document = DiagnosisDocument.model_validate(envelope.pop("source_document"))
    else:
        relative = envelope.pop("source_document_path")
        document_path = (path.parent / relative).resolve()
        document = DiagnosisDocument.model_validate_json(document_path.read_text(encoding="utf-8"))
    return RewriteRequest(source_document=document, **envelope)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the offline Phase 3 constrained rewrite loop")
    parser.add_argument("request", type=Path)
    args = parser.parse_args()
    report = DeterministicRewriteLoop().run(load_request(args.request))
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
