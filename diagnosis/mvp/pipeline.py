"""Offline deterministic reference pipeline for the Phase 2 diagnosis MVP."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from diagnosis.mvp.models import (
    ConsensusIssue,
    CounterReview,
    DiagnosticChain,
    DiagnosticMVPReport,
    EvidenceBoundStatement,
    ExpertFinding,
    ExpertPerspective,
    ExpertRun,
    IssuePriority,
)
from diagnosis.evaluation.offline import OfflineBoundary
from diagnosis.schemas import (
    ChangedDimension,
    ConfidenceAssessment,
    ContentBeat,
    DiagnosisClaim,
    DiagnosisDocument,
    Disagreement,
    Provenance,
    ReviewerJudgment,
    ReviewerStance,
    SegmentType,
)


RULESET_VERSION = "0.1-explicit"
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_PROGRESS_DIMENSIONS = {
    ChangedDimension.KNOWLEDGE,
    ChangedDimension.GOAL,
    ChangedDimension.CHOICE,
    ChangedDimension.RELATIONSHIP,
    ChangedDimension.STAKES,
    ChangedDimension.CAUSALITY,
    ChangedDimension.PREDICTION,
}


class DeterministicDiagnosticMVP:
    """Run a small, explicit ruleset without a model provider or network access."""

    _expert_ids = {
        ExpertPerspective.OPENING_PROMISE: "expert-opening-v0.1",
        ExpertPerspective.CAUSAL_ACTION: "expert-causality-v0.1",
        ExpertPerspective.INFORMATION_PROGRESS: "expert-information-v0.1",
        ExpertPerspective.EMOTIONAL_PAYOFF: "expert-payoff-v0.1",
        ExpertPerspective.AUDIOVISUAL_FEASIBILITY: "expert-audiovisual-v0.1",
    }

    def analyze(self, document: DiagnosisDocument) -> DiagnosticMVPReport:
        boundary = OfflineBoundary()
        with boundary:
            return self._analyze_offline(document, boundary)

    def _analyze_offline(
        self,
        document: DiagnosisDocument,
        boundary: OfflineBoundary,
    ) -> DiagnosticMVPReport:
        findings: list[ExpertFinding] = []
        runs: list[ExpertRun] = []

        # Each expert receives a deep copy and only its own rule function.  This
        # preserves the isolation contract even in this deterministic reference.
        for perspective in ExpertPerspective:
            expert_id = self._expert_ids[perspective]
            isolated_document = document.model_copy(deep=True)
            perspective_findings = self._run_expert(perspective, expert_id, isolated_document)
            findings.extend(perspective_findings)
            runs.append(
                ExpertRun(
                    expert_id=expert_id,
                    perspective=perspective,
                    context_isolation_id=f"isolation:{perspective.value}",
                    finding_ids=[finding.id for finding in perspective_findings],
                    provenance=self._provenance(
                        f"expert-run:{perspective.value}",
                        method="isolated_deterministic_expert",
                    ),
                )
            )

        counter_reviews = [self._counter_review(finding, document) for finding in findings]
        issues = [
            self._aggregate(finding, review)
            for finding, review in zip(findings, counter_reviews, strict=True)
        ]
        priorities = {priority: index for index, priority in enumerate(IssuePriority)}
        ordered = sorted(issues, key=lambda issue: (priorities[issue.priority], issue.id))

        return DiagnosticMVPReport(
            source_document=self._stable_source_snapshot(document),
            expert_runs=runs,
            findings=findings,
            counter_reviews=counter_reviews,
            issues=issues,
            top_bottleneck_issue_ids=[issue.id for issue in ordered[:3]],
            external_api_calls=boundary.external_call_attempts,
            provenance=self._provenance("report", method="deterministic_phase2_pipeline"),
        )

    @classmethod
    def _stable_source_snapshot(cls, document: DiagnosisDocument) -> DiagnosisDocument:
        """Remove default UUID/time entropy from a report's embedded input snapshot."""

        snapshot = document.model_copy(deep=True)
        for index, segment in enumerate(snapshot.segments):
            segment.provenance = cls._stable_input_provenance(
                segment.provenance,
                owner_id=f"segment:{segment.id or index}",
            )
        for index, beat in enumerate(snapshot.beats):
            if beat.provenance is not None:
                beat.provenance = cls._stable_input_provenance(
                    beat.provenance,
                    owner_id=f"beat:{beat.id or index}",
                )
        for index, claim in enumerate(snapshot.claims):
            if "id" not in claim.model_fields_set:
                claim.id = f"source-claim:{index}"
            if claim.provenance is not None:
                claim.provenance = cls._stable_input_provenance(
                    claim.provenance,
                    owner_id=f"claim:{claim.id}",
                )
        for index, fact in enumerate(snapshot.facts):
            fact.provenance = cls._stable_input_provenance(
                fact.provenance,
                owner_id=f"fact:{fact.id or index}",
            )
        return snapshot

    @staticmethod
    def _stable_input_provenance(provenance: Provenance, *, owner_id: str) -> Provenance:
        payload = provenance.model_dump(mode="python")
        if "id" not in provenance.model_fields_set:
            payload["id"] = f"prov:input:{owner_id}"
        if "created_at" not in provenance.model_fields_set:
            payload["created_at"] = _EPOCH
        return Provenance.model_validate(payload)

    def _run_expert(
        self,
        perspective: ExpertPerspective,
        expert_id: str,
        document: DiagnosisDocument,
    ) -> list[ExpertFinding]:
        if perspective == ExpertPerspective.OPENING_PROMISE:
            finding = self._opening_without_task(expert_id, document)
            return [finding] if finding else []
        if perspective == ExpertPerspective.INFORMATION_PROGRESS:
            return self._stalled_progression(expert_id, document)
        if perspective == ExpertPerspective.EMOTIONAL_PAYOFF:
            finding = self._unclosed_loop(expert_id, document)
            return [finding] if finding else []
        # Phase 2 v0.1 intentionally has no lexical or semantic heuristics for
        # causality and audiovisual quality.  Those perspectives still run and
        # return no finding rather than pretending that uncalibrated rules work.
        return []

    def _opening_without_task(
        self,
        expert_id: str,
        document: DiagnosisDocument,
    ) -> ExpertFinding | None:
        beats = sorted(document.beats, key=lambda beat: beat.order)
        if not beats:
            return None
        timed_window = [
            beat for beat in beats if beat.timing is not None and beat.timing.start_sec < 10.0
        ]
        window = timed_window or beats[:1]
        trackable_dimensions = {
            ChangedDimension.GOAL,
            ChangedDimension.CHOICE,
            ChangedDimension.STAKES,
            ChangedDimension.CAUSALITY,
            ChangedDimension.PREDICTION,
        }
        is_trackable = any(
            beat.exit_state.expects
            or beat.exit_state.open_questions
            or trackable_dimensions.intersection(beat.changed_dimensions)
            for beat in window
        )
        if is_trackable:
            return None

        return self._finding(
            expert_id=expert_id,
            perspective=ExpertPerspective.OPENING_PROMISE,
            rule_id="explicit.opening_without_trackable_task",
            beats=window,
            observation="开场观察窗内没有出现可追踪的目标、选择、代价、预测或开放问题。",
            interpretation="当前开场建立了信息，但尚未建立可持续追踪的本集观看任务。",
            risk="陌生观众可能在获得明确观看理由之前离开；这只是内容侧风险假设。",
            action="保留必要设定，同时前置一个能建立目标、选择或待回答问题的可见行动。",
            verification="让不知前情的目标观众复述开场主体、处境和接下来想知道的问题。",
            alternatives=["这段内容可能是题材必需的世界观铺垫或有意的氛围建立。"],
            priority=IssuePriority.P1,
        )

    def _stalled_progression(
        self,
        expert_id: str,
        document: DiagnosisDocument,
    ) -> list[ExpertFinding]:
        beats = sorted(document.beats, key=lambda beat: beat.order)
        findings: list[ExpertFinding] = []
        for previous, current in zip(beats, beats[1:]):
            same_task_state = (
                previous.exit_state.expects == current.exit_state.expects
                and previous.exit_state.open_questions == current.exit_state.open_questions
            )
            provides_progress = bool(_PROGRESS_DIMENSIONS.intersection(current.changed_dimensions))
            if not same_task_state or provides_progress:
                continue
            findings.append(
                self._finding(
                    expert_id=expert_id,
                    perspective=ExpertPerspective.INFORMATION_PROGRESS,
                    rule_id="explicit.adjacent_beat_without_task_progress",
                    beats=[previous, current],
                    observation=(
                        f"相邻 Beat {previous.id} 与 {current.id} 的预测和开放问题未变化，"
                        "后一 Beat 也未改变知识、目标、选择、关系、代价或因果。"
                    ),
                    interpretation="该相邻区间没有推进已经建立的观看任务。",
                    risk="如果该停顿没有明确风格功能，观众可能感到信息或行动原地踏步。",
                    action="合并或压缩重复区间，或者让后一 Beat 增加新的证据、选择、代价或预测修正。",
                    verification="由编剧逐项确认压缩前后保留的信息、情绪功能和人物语气。",
                    alternatives=["该区间可能承担蓄势、人物塑造、喜剧节奏或审美停顿。"],
                    priority=IssuePriority.P2,
                )
            )
        return findings

    def _unclosed_loop(
        self,
        expert_id: str,
        document: DiagnosisDocument,
    ) -> ExpertFinding | None:
        beats = sorted(document.beats, key=lambda beat: beat.order)
        opened_by: dict[str, ContentBeat] = {}
        closed: set[str] = set()
        for beat in beats:
            for loop_id in beat.open_loop_ids:
                opened_by.setdefault(loop_id, beat)
            closed.update(beat.closed_loop_ids)
        unresolved = sorted(set(opened_by) - closed)
        if not unresolved:
            return None
        evidence_beats = list(dict.fromkeys([opened_by[loop_id].id for loop_id in unresolved]))
        selected = [beat for beat in beats if beat.id in evidence_beats]
        return self._finding(
            expert_id=expert_id,
            perspective=ExpertPerspective.EMOTIONAL_PAYOFF,
            rule_id="explicit.open_loop_not_closed_in_document",
            beats=selected,
            observation=f"当前文档打开但未闭合的观看问题为：{', '.join(unresolved)}。",
            interpretation="这些观看问题在当前输入范围内没有完成或提供局部兑现。",
            risk="若它们并非有意的跨集悬念，结尾可能缺少对当前观看任务的推进或兑现。",
            action="确认每个未闭合问题是本集兑现、局部推进，还是明确留作跨集悬念。",
            verification="由人工按剧集边界核对每个问题的预定兑现集数和本集新增线索。",
            alternatives=["未闭合问题可能是设计明确、且已有局部推进的跨集悬念。"],
            priority=IssuePriority.P2,
        )

    def _finding(
        self,
        *,
        expert_id: str,
        perspective: ExpertPerspective,
        rule_id: str,
        beats: list[ContentBeat],
        observation: str,
        interpretation: str,
        risk: str,
        action: str,
        verification: str,
        alternatives: list[str],
        priority: IssuePriority,
    ) -> ExpertFinding:
        beat_ids = [beat.id for beat in beats]
        segment_ids = list(dict.fromkeys(segment_id for beat in beats for segment_id in beat.segment_ids))
        suffix = ":".join(beat_ids)
        finding_id = f"finding:{rule_id}:{suffix}"
        provenance = self._provenance(finding_id, method=f"rule:{rule_id}")
        confidence = ConfidenceAssessment(
            level="medium",
            reasons=["规则只使用可定位的结构字段", "尚未在专家盲测集上完成校准"],
            calibrated=False,
        )

        def claim(level: str, statement: str, *, alternates: list[str] | None = None) -> DiagnosisClaim:
            return DiagnosisClaim(
                id=f"{finding_id}:{level}",
                claim_level=level,
                statement=statement,
                evidence_segment_ids=segment_ids,
                evidence_beat_ids=beat_ids,
                evidence_grade="E1",
                alternative_explanations=alternates or [],
                counterevidence=[],
                uncertainty_reasons=["仅基于当前结构化脚本，未使用真实发布数据"],
                confidence=confidence.model_copy(deep=True),
                provenance=provenance.model_copy(deep=True),
            )

        bound = lambda statement: EvidenceBoundStatement(  # noqa: E731
            statement=statement,
            evidence_segment_ids=segment_ids,
            evidence_beat_ids=beat_ids,
            provenance=provenance.model_copy(deep=True),
        )
        finding = ExpertFinding(
            id=finding_id,
            expert_id=expert_id,
            perspective=perspective,
            rule_id=rule_id,
            chain=DiagnosticChain(
                observation=claim("observation", observation),
                interpretation=claim("interpretation", interpretation, alternates=alternatives),
                risk_hypothesis=claim("risk_hypothesis", risk, alternates=alternatives),
                action=bound(action),
                verification=bound(verification),
            ),
            confidence=confidence,
            provenance=provenance,
        )
        # Keep priority with the rule without adding an uncalibrated numeric score.
        finding.provenance.metadata["priority"] = priority.value
        return finding

    def _counter_review(
        self,
        finding: ExpertFinding,
        document: DiagnosisDocument,
    ) -> CounterReview:
        segment_ids = finding.chain.observation.evidence_segment_ids
        beat_ids = finding.chain.observation.evidence_beat_ids
        segments = {segment.id: segment for segment in document.segments}
        beats = {beat.id: beat for beat in document.beats}
        alternatives = list(finding.chain.interpretation.alternative_explanations)

        supports = False
        rationale = "存在合理替代解释，当前证据不能排除创作意图，需要人工确认。"
        if finding.rule_id == "explicit.opening_without_trackable_task":
            relevant = [segments[segment_id] for segment_id in segment_ids]
            timed = [beats[beat_id] for beat_id in beat_ids if beats[beat_id].timing is not None]
            duration = max((beat.timing.end_sec for beat in timed), default=0.0)
            supports = duration >= 6.0 and all(
                segment.segment_type
                in {SegmentType.NARRATION, SegmentType.SCENE_HEADING, SegmentType.CAPTION}
                for segment in relevant
            )
            if supports:
                rationale = "已尝试按必要铺垫解释，但连续六秒以上只有设定信息，仍没有可追踪任务。"
        elif finding.rule_id == "explicit.adjacent_beat_without_task_progress":
            timed = [beats[beat_id] for beat_id in beat_ids if beats[beat_id].timing is not None]
            duration = (
                max(beat.timing.end_sec for beat in timed) - min(beat.timing.start_sec for beat in timed)
                if timed
                else 0.0
            )
            supports = duration >= 4.0
            if supports:
                rationale = "已尝试按蓄势或审美停顿解释，但结构字段显示该区间持续较长且观看任务无更新。"

        stance = ReviewerStance.SUPPORTS if supports else ReviewerStance.UNCERTAIN
        level = "medium" if supports else "low"
        provenance = self._provenance(
            f"counter:{finding.id}",
            method="adversarial_deterministic_review",
        )
        return CounterReview(
            id=f"counter:{finding.id}",
            finding_id=finding.id,
            reviewer_id="counter-reviewer-v0.1",
            stance=stance,
            rationale=EvidenceBoundStatement(
                statement=rationale,
                evidence_segment_ids=segment_ids,
                evidence_beat_ids=beat_ids,
                provenance=provenance.model_copy(deep=True),
            ),
            alternative_explanations=alternatives,
            counterevidence=[],
            confidence=ConfidenceAssessment(
                level=level,
                reasons=["反方复核仅使用同一组可定位证据", "题材与创作意图尚未由人工确认"],
                calibrated=False,
            ),
            provenance=provenance,
        )

    def _aggregate(self, finding: ExpertFinding, review: CounterReview) -> ConsensusIssue:
        judgments = [
            ReviewerJudgment(
                reviewer_id=finding.expert_id,
                stance="supports",
                rationale=finding.chain.interpretation.statement,
                confidence=finding.confidence.level,
            ),
            ReviewerJudgment(
                reviewer_id=review.reviewer_id,
                stance=review.stance,
                rationale=review.rationale.statement,
                confidence=review.confidence.level,
            ),
        ]
        derived = Disagreement(
            id=f"disagreement:{finding.id}",
            topic=finding.rule_id,
            judgments=judgments,
            alternative_explanations=review.alternative_explanations,
        )
        confidence = ConfidenceAssessment(
            level="medium" if derived.status == "consensus" else "low",
            reasons=(
                ["独立专家与反方复核结论一致", "证据仍只达到 E1，未完成校准"]
                if derived.status == "consensus"
                else ["独立专家与反方复核存在分歧", "需要人工确认创作意图"]
            ),
            calibrated=False,
        )
        priority = IssuePriority(finding.provenance.metadata["priority"])
        return ConsensusIssue(
            id=f"issue:{finding.id}",
            rule_id=finding.rule_id,
            finding_ids=[finding.id],
            evidence_segment_ids=finding.chain.observation.evidence_segment_ids,
            evidence_beat_ids=finding.chain.observation.evidence_beat_ids,
            judgments=judgments,
            status=derived.status,
            requires_human_confirmation=derived.requires_human_confirmation,
            alternative_explanations=review.alternative_explanations,
            confidence=confidence,
            priority=priority,
            provenance=self._provenance(
                f"issue:{finding.id}",
                method="evidence_only_aggregator",
            ),
        )

    @staticmethod
    def _provenance(owner_id: str, *, method: str) -> Provenance:
        return Provenance(
            id=f"prov:{owner_id}",
            source_type="derived",
            source_id=RULESET_VERSION,
            method=method,
            created_at=_EPOCH,
            metadata={"ruleset_version": RULESET_VERSION},
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the offline Phase 2 diagnostic MVP")
    parser.add_argument("document", type=Path)
    args = parser.parse_args()
    document = DiagnosisDocument.model_validate_json(args.document.read_text(encoding="utf-8"))
    report = DeterministicDiagnosticMVP().analyze(document)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
