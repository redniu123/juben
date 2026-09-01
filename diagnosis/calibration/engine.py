"""Fail-closed, descriptive-only Phase 5B calibration engine."""

from __future__ import annotations

import math
from collections import Counter

from diagnosis.calibration.models import (
    AnonymizationStatus,
    CalibrationGates,
    CalibrationReport,
    CalibrationStatus,
    ComparabilityStatus,
    ComparisonAudit,
    ComparisonPlan,
    ConfidenceInterval,
    DatasetKind,
    HumanReviewStatus,
    InferenceLevel,
    MatchingDimension,
    MetricComparisonResult,
    MetricDirection,
    MetricInterpretation,
    MetricKind,
    ObservationRole,
    Phase5BTrial,
    PublicationObservation,
    StudyDesign,
    TrialMetricValue,
)


REQUIRED_MATCHED_DIMENSIONS = frozenset(
    {
        MatchingDimension.ANONYMOUS_ACCOUNT_ID,
        MatchingDimension.CONTENT_TYPE,
        MatchingDimension.GENRE,
        MatchingDimension.DURATION,
        MatchingDimension.TRAFFIC_SOURCE,
        MatchingDimension.PAID_TRAFFIC,
    }
)


def _wilson_95(numerator: int, denominator: int) -> ConfidenceInterval:
    z = 1.959963984540054
    proportion = numerator / denominator
    denominator_term = 1 + z * z / denominator
    center = (proportion + z * z / (2 * denominator)) / denominator_term
    spread = (
        z
        * math.sqrt(
            proportion * (1 - proportion) / denominator
            + z * z / (4 * denominator * denominator)
        )
        / denominator_term
    )
    return ConfidenceInterval(lower=max(0.0, center - spread), upper=min(1.0, center + spread))


class Phase5BCalibrator:
    """Audit comparability and compute bounded descriptive deltas only."""

    def __init__(
        self,
        trial: Phase5BTrial,
        *,
        source_artifacts_verified: bool = False,
        external_api_calls: int = 0,
    ) -> None:
        self.trial = trial.model_copy(deep=True)
        self.source_artifacts_verified = source_artifacts_verified
        self.external_api_calls = external_api_calls
        self._observations = {item.observation_id: item for item in self.trial.observations}
        self._definitions = {item.metric_id: item for item in self.trial.metric_definitions}

    def build_report(self) -> CalibrationReport:
        comparisons = [self._audit_comparison(item) for item in self.trial.comparisons]
        roles = Counter(item.role for item in self.trial.observations)
        compared_case_ids = {
            self._observations[item.baseline_observation_id].case_id
            for item in self.trial.comparisons
        } | {
            self._observations[item.candidate_observation_id].case_id
            for item in self.trial.comparisons
        }
        real_data = self.trial.dataset_kind == DatasetKind.AUTHORIZED_REAL_OUTCOMES
        anonymized = self.trial.anonymization.status == AnonymizationStatus.APPLIED
        comparable = any(item.comparability != ComparabilityStatus.BLOCKED for item in comparisons)
        gates = CalibrationGates(
            authorized_real_data=real_data and self.trial.authorization.use_authorized,
            anonymized=anonymized,
            source_artifacts_verified=self.source_artifacts_verified,
            comparable_versions=comparable,
            ordinary_control_present=roles[ObservationRole.ORDINARY_CONTROL] > 0,
            failure_control_present=roles[ObservationRole.FAILURE_CONTROL] > 0,
            multi_case_comparison=len(compared_case_ids) >= 2,
            human_confirmation=self.trial.human_review.status == HumanReviewStatus.CONFIRMED,
        )
        blockers = self._global_blockers(gates)
        warnings = [
            "所有数值结果默认是描述性关联；没有满足设计和人工复核门槛时不得解释为改稿因果。",
            "本报告不生成平台阈值、题材 Profile、产品总分或自动规则晋级。",
        ]
        if self.trial.human_review.status == HumanReviewStatus.REJECTED:
            blockers.append("人工复核已拒绝本次校准提交。")

        status = self._status(gates, comparisons)
        return CalibrationReport(
            trial_id=self.trial.trial_id,
            dataset_kind=self.trial.dataset_kind,
            status=status,
            generated_from_checksum=self.trial.content_checksum,
            gates=gates,
            comparisons=comparisons,
            blockers=blockers,
            warnings=warnings,
            external_api_calls=self.external_api_calls,
        )

    def _status(
        self,
        gates: CalibrationGates,
        comparisons: list[ComparisonAudit],
    ) -> CalibrationStatus:
        if self.trial.dataset_kind == DatasetKind.SYNTHETIC_CONTRACT_FIXTURE:
            return CalibrationStatus.CONTRACT_VALIDATION_ONLY
        if not gates.authorized_real_data or not gates.anonymized:
            return CalibrationStatus.BLOCKED
        if all(item.comparability == ComparabilityStatus.BLOCKED for item in comparisons):
            return CalibrationStatus.BLOCKED
        review_ready = all(
            (
                gates.source_artifacts_verified,
                gates.comparable_versions,
                gates.ordinary_control_present,
                gates.failure_control_present,
                gates.multi_case_comparison,
                gates.human_confirmation,
            )
        )
        if review_ready:
            return CalibrationStatus.HUMAN_REVIEW_READY
        return CalibrationStatus.DESCRIPTIVE_ONLY

    def _global_blockers(self, gates: CalibrationGates) -> list[str]:
        if self.trial.dataset_kind == DatasetKind.SYNTHETIC_CONTRACT_FIXTURE:
            return ["synthetic contract fixture 只能验证管线，不能作为真实效果校准证据。"]
        blockers = []
        checks = (
            (gates.authorized_real_data, "缺少经明确授权的真实发布结果。"),
            (gates.anonymized, "真实发布数据尚未完成匿名化。"),
            (gates.source_artifacts_verified, "来源数据文件尚未完成字节数与 SHA-256 校验。"),
            (gates.comparable_versions, "没有通过可比性审计的版本对。"),
            (gates.ordinary_control_present, "缺少普通表现案例对照。"),
            (gates.failure_control_present, "缺少失败案例对照。"),
            (gates.multi_case_comparison, "缺少至少两个独立案例的版本比较。"),
            (gates.human_confirmation, "缺少人工确认的校准结论。"),
        )
        blockers.extend(message for passed, message in checks if not passed)
        return blockers

    def _audit_comparison(self, plan: ComparisonPlan) -> ComparisonAudit:
        baseline = self._observations[plan.baseline_observation_id]
        candidate = self._observations[plan.candidate_observation_id]
        blockers = []
        warnings = []

        if plan.design == StudyDesign.MATCHED_VERSION:
            missing = sorted(item.value for item in REQUIRED_MATCHED_DIMENSIONS - set(plan.matching_dimensions))
            if missing:
                blockers.append(f"matched_version 缺少预声明匹配维度: {missing}")
        self._compare_dimension(
            plan,
            MatchingDimension.ANONYMOUS_ACCOUNT_ID,
            baseline.anonymous_account_id == candidate.anonymous_account_id,
            blockers,
        )
        self._compare_dimension(
            plan,
            MatchingDimension.CONTENT_TYPE,
            baseline.content_type == candidate.content_type,
            blockers,
        )
        self._compare_dimension(
            plan,
            MatchingDimension.GENRE,
            baseline.genre == candidate.genre,
            blockers,
        )
        duration_difference = abs(candidate.duration_sec - baseline.duration_sec) / max(
            baseline.duration_sec, candidate.duration_sec
        )
        self._compare_dimension(
            plan,
            MatchingDimension.DURATION,
            duration_difference <= 0.10,
            blockers,
        )
        self._compare_dimension(
            plan,
            MatchingDimension.TRAFFIC_SOURCE,
            baseline.traffic_source == candidate.traffic_source,
            blockers,
        )
        self._compare_dimension(
            plan,
            MatchingDimension.PAID_TRAFFIC,
            baseline.paid_traffic == candidate.paid_traffic,
            blockers,
        )

        publication_gap = abs((candidate.published_at - baseline.published_at).total_seconds()) / 86400
        if publication_gap > plan.max_publication_gap_days:
            blockers.append(
                f"publication_gap_days={publication_gap:.3f} 超过预声明上限 "
                f"{plan.max_publication_gap_days}"
            )
        if plan.unresolved_confounders:
            warnings.append(f"仍有未解决混杂因素: {sorted(plan.unresolved_confounders)}")
        if not plan.declared_before_analysis:
            warnings.append("比较方案是在结果分析后声明，只能作探索性描述。")
        if plan.design == StudyDesign.OBSERVATIONAL:
            warnings.append("observational 设计不支持改稿因果结论。")

        comparability = (
            ComparabilityStatus.BLOCKED
            if blockers
            else ComparabilityStatus.LIMITED
            if warnings
            else ComparabilityStatus.COMPARABLE
        )
        metric_results = [
            self._compare_metric(plan, baseline, candidate, metric_id, comparability)
            for metric_id in plan.metric_ids
        ]
        return ComparisonAudit(
            comparison_id=plan.comparison_id,
            design=plan.design,
            comparability=comparability,
            blockers=blockers,
            warnings=warnings,
            metric_results=metric_results,
        )

    @staticmethod
    def _compare_dimension(
        plan: ComparisonPlan,
        dimension: MatchingDimension,
        matches: bool,
        blockers: list[str],
    ) -> None:
        if dimension in plan.matching_dimensions and not matches:
            blockers.append(f"预声明匹配维度 {dimension.value} 不一致")

    def _compare_metric(
        self,
        plan: ComparisonPlan,
        baseline: PublicationObservation,
        candidate: PublicationObservation,
        metric_id: str,
        comparability: ComparabilityStatus,
    ) -> MetricComparisonResult:
        baseline_value = self._metric_value(baseline, metric_id)
        candidate_value = self._metric_value(candidate, metric_id)
        definition = self._definitions[metric_id]
        absolute_delta = candidate_value.value - baseline_value.value
        relative_delta = (
            absolute_delta / baseline_value.value if baseline_value.value != 0 else None
        )
        inference = InferenceLevel.DESCRIPTIVE_ONLY
        if (
            plan.design == StudyDesign.RANDOMIZED_AB
            and comparability == ComparabilityStatus.COMPARABLE
            and not plan.unresolved_confounders
        ):
            inference = InferenceLevel.CONTROLLED_ASSOCIATION

        interpretation = self._interpretation(definition.direction, absolute_delta, comparability)
        baseline_interval = None
        candidate_interval = None
        if definition.kind == MetricKind.RATE:
            assert baseline_value.numerator is not None and baseline_value.denominator is not None
            assert candidate_value.numerator is not None and candidate_value.denominator is not None
            baseline_interval = _wilson_95(baseline_value.numerator, baseline_value.denominator)
            candidate_interval = _wilson_95(candidate_value.numerator, candidate_value.denominator)

        caveats = list(definition.forbidden_inferences)
        caveats.extend(definition.confounders)
        caveats.append("差值未自动校正多重比较、样本选择或平台分发偏差。")
        return MetricComparisonResult(
            metric_id=metric_id,
            baseline_value=baseline_value.value,
            candidate_value=candidate_value.value,
            absolute_delta=absolute_delta,
            relative_delta=relative_delta,
            baseline_interval=baseline_interval,
            candidate_interval=candidate_interval,
            interpretation=interpretation,
            inference_level=inference,
            caveats=sorted(set(caveats)),
        )

    @staticmethod
    def _metric_value(observation: PublicationObservation, metric_id: str) -> TrialMetricValue:
        return next(item for item in observation.metric_values if item.metric_id == metric_id)

    @staticmethod
    def _interpretation(
        direction: MetricDirection,
        delta: float,
        comparability: ComparabilityStatus,
    ) -> MetricInterpretation:
        if comparability == ComparabilityStatus.BLOCKED:
            return MetricInterpretation.NOT_INTERPRETABLE
        if direction == MetricDirection.GUARDRAIL_ONLY:
            return MetricInterpretation.GUARDRAIL_REVIEW
        if math.isclose(delta, 0.0, rel_tol=0, abs_tol=1e-12):
            return MetricInterpretation.UNCHANGED
        improved = delta > 0 if direction == MetricDirection.HIGHER_IS_BETTER else delta < 0
        return MetricInterpretation.IMPROVED if improved else MetricInterpretation.WORSENED
