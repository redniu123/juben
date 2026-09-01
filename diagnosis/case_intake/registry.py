"""Fail-closed registry and candidate-learning queue for Phase 5A."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from diagnosis.case_intake.loader import load_case_card
from diagnosis.case_intake.models import (
    CaseCard,
    CaseRegressionQueueItem,
    CaseSummary,
    LearningCandidate,
    LearningReport,
)
from diagnosis.codebook import load_codebook
from diagnosis.evaluation.offline import OfflineBoundary


PHASE_CONTRACT_MAPPINGS = frozenset(
    {
        "phase2:evidence_bound_chain",
        "phase2:observation_interpretation_risk_action_verification",
        "phase4:viewer_state_timeline",
        "phase4:issue_cards",
        "phase4:regression_samples",
    }
)


class RulePromotionBlocked(RuntimeError):
    """Raised because Phase 5A never promotes a case candidate automatically."""


class CaseIntakeRegistry:
    def __init__(self, *, cards: list[CaseCard], external_api_calls: int) -> None:
        self.cards = sorted(
            [card.model_copy(deep=True) for card in cards],
            key=lambda card: card.case_id,
        )
        self.external_api_calls = external_api_calls
        self._validate_registry()

    @classmethod
    def from_cards(
        cls,
        cards: list[CaseCard],
        *,
        external_api_calls: int,
    ) -> "CaseIntakeRegistry":
        return cls(cards=cards, external_api_calls=external_api_calls)

    @classmethod
    def load_directory(
        cls,
        directory: str | Path,
        *,
        authorized_roots: Mapping[str, Path] | None = None,
    ) -> "CaseIntakeRegistry":
        directory_path = Path(directory)
        paths = sorted(directory_path.glob("*.json"), key=lambda path: path.name)
        if not paths:
            raise ValueError(f"no Case Card JSON files found in {directory_path}")
        boundary = OfflineBoundary()
        with boundary:
            cards = [
                load_case_card(path, authorized_roots=authorized_roots)
                for path in paths
            ]
        return cls(cards=cards, external_api_calls=boundary.external_call_attempts)

    def _validate_registry(self) -> None:
        case_ids = [card.case_id for card in self.cards]
        if len(case_ids) != len(set(case_ids)):
            raise ValueError("duplicate case_id values are not allowed")
        source_bundles = [card.source_bundle_hash for card in self.cards]
        if len(source_bundles) != len(set(source_bundles)):
            raise ValueError("duplicate source bundle values are not allowed")

        codebook_ids = {f"codebook:{item.id}" for item in load_codebook().dimensions}
        allowed_mappings = codebook_ids | PHASE_CONTRACT_MAPPINGS
        for card in self.cards:
            for mechanism in card.transferable_mechanisms:
                unknown = sorted(set(mechanism.target_mappings) - allowed_mappings)
                if unknown:
                    raise ValueError(
                        f"{card.case_id}:{mechanism.id} has unknown contract mappings: {unknown}"
                    )

    def build_learning_report(self) -> LearningReport:
        candidates = []
        regression_queue = []
        rejected = []
        for card in self.cards:
            if card.rule_status.value == "rejected_as_rule":
                rejected.append(
                    f"{card.case_id}: 单案例 E1 内容只能保留为格式案例或反例，不能写入核心规则。"
                )
            for mechanism in card.transferable_mechanisms:
                candidate = LearningCandidate(
                    id=f"candidate:{card.case_id}:{mechanism.id}",
                    case_id=card.case_id,
                    mechanism_id=mechanism.id,
                    statement=mechanism.mechanism,
                    status=mechanism.candidate_status,
                    evidence_location_ids=mechanism.evidence_location_ids,
                    target_mappings=mechanism.target_mappings,
                    limitations=mechanism.limitations,
                )
                candidates.append(candidate)
                regression_queue.append(
                    CaseRegressionQueueItem(
                        id=f"case-regression:{card.case_id}:{mechanism.id}",
                        case_id=card.case_id,
                        candidate_id=candidate.id,
                        purpose=(
                            "format_regression"
                            if card.rule_status.value == "rejected_as_rule"
                            else "multi_case_comparison"
                        ),
                        evidence_location_ids=mechanism.evidence_location_ids,
                    )
                )
        candidates.sort(key=lambda item: item.id)
        regression_queue.sort(key=lambda item: item.id)
        return LearningReport(
            case_count=len(self.cards),
            cases=[
                CaseSummary(
                    case_id=card.case_id,
                    evidence_grade=card.evidence_grade,
                    rule_status=card.rule_status,
                    mechanism_count=len(card.transferable_mechanisms),
                    performance_data_present=card.performance_data is not None,
                    frozen=card.frozen,
                )
                for card in self.cards
            ],
            candidates=candidates,
            regression_queue=regression_queue,
            rejected_as_rules=rejected,
            phase5b_contract_version="5B.2",
            phase5b_blockers=[
                "缺少经授权且匿名化的真实发布指标值及完整指标口径。",
                "缺少指标日期范围、适用账号/题材/时长/流量范围与截至日期。",
                "缺少失效条件、流量与账号等混杂因素记录以及可比版本设计。",
                "缺少多案例普通/失败对照、人工确认和真实数据校准。",
            ],
            external_api_calls=self.external_api_calls,
        )

    def promote_candidate(self, candidate_id: str) -> None:
        known_ids = {candidate.id for candidate in self.build_learning_report().candidates}
        if candidate_id not in known_ids:
            raise KeyError(f"unknown learning candidate: {candidate_id}")
        raise RulePromotionBlocked(
            "Phase 5A prohibits automatic Codebook promotion; human confirmation, "
            "multi-case comparison, and real-data calibration are all required"
        )
