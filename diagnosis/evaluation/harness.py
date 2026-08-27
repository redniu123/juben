"""Replay-based Phase 0.5 harness that never imports or calls an LLM provider."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

from diagnosis.evaluation.models import EvaluationCase, EvaluationFixture, EvaluationReport
from diagnosis.evaluation.offline import OfflineBoundary


def load_fixture(path: str | Path) -> EvaluationFixture:
    fixture = EvaluationFixture.model_validate_json(Path(path).read_text(encoding="utf-8"))
    if fixture.split == "blind":
        if not fixture.frozen:
            raise ValueError("blind fixtures must be frozen")
        if not fixture.verify_content_checksum():
            raise ValueError("blind fixture content checksum mismatch")
    return fixture


def interval_iou(left: tuple[float, float], right: tuple[float, float]) -> float:
    intersection = max(0.0, min(left[1], right[1]) - max(left[0], right[0]))
    union = max(left[1], right[1]) - min(left[0], right[0])
    if union == 0:
        return 1.0 if left == right else 0.0
    return intersection / union


def cohen_kappa(label_pairs: list[tuple[str, str]]) -> float | None:
    """Compute Cohen's kappa for two categorical annotators without scipy."""

    if not label_pairs:
        return None
    total = len(label_pairs)
    observed = sum(left == right for left, right in label_pairs) / total
    left_counts = Counter(left for left, _ in label_pairs)
    right_counts = Counter(right for _, right in label_pairs)
    labels = set(left_counts) | set(right_counts)
    expected = sum((left_counts[label] / total) * (right_counts[label] / total) for label in labels)
    if expected == 1.0:
        return 1.0 if observed == 1.0 else 0.0
    return (observed - expected) / (1.0 - expected)


class EvaluationHarness:
    """Evaluate already-materialized predictions with deterministic metrics."""

    def evaluate(self, cases: list[EvaluationCase]) -> EvaluationReport:
        if not cases:
            raise ValueError("at least one evaluation case is required")

        boundary = OfflineBoundary()
        with boundary:
            return self._evaluate_offline(cases, boundary)

    def _evaluate_offline(
        self,
        cases: list[EvaluationCase],
        boundary: OfflineBoundary,
    ) -> EvaluationReport:

        segment_hits = 0
        segment_total = 0
        timing_scores: list[float] = []
        evidence_total = 0
        evidence_valid = 0
        invalid_references: list[str] = []
        label_topics = 0
        disagreement_topics = 0
        categorical_pairs: list[tuple[str, str]] = []

        for case in cases:
            gold_segments = {segment.id: segment for segment in case.gold.segments}
            predicted_segments = {segment.id: segment for segment in case.prediction.segments}
            for segment_id in set(gold_segments) | set(predicted_segments):
                segment_total += 1
                segment_hits += int(
                    segment_id in gold_segments
                    and segment_id in predicted_segments
                    and predicted_segments[segment_id].segment_type == gold_segments[segment_id].segment_type
                )

            gold_beats = {beat.id: beat for beat in case.gold.beats}
            predicted_beats = {beat.id: beat for beat in case.prediction.beats}
            for beat_id in set(gold_beats) | set(predicted_beats):
                if beat_id in gold_beats and beat_id in predicted_beats:
                    timing_scores.append(
                        interval_iou(
                            predicted_beats[beat_id].timing_range_sec,
                            gold_beats[beat_id].timing_range_sec,
                        )
                    )
                else:
                    timing_scores.append(0.0)

            valid_segment_ids = {segment.id for segment in case.prediction.segments}
            for beat in case.prediction.beats:
                for segment_id in beat.evidence_segment_ids:
                    evidence_total += 1
                    if segment_id in valid_segment_ids:
                        evidence_valid += 1
                    else:
                        invalid_references.append(f"{case.case_id}:{segment_id}")
            for claim in case.prediction.claims:
                for segment_id in claim.evidence_segment_ids:
                    evidence_total += 1
                    if segment_id in valid_segment_ids:
                        evidence_valid += 1
                    else:
                        invalid_references.append(f"{case.case_id}:{segment_id}")

            if len(case.expert_annotations) != 2:
                raise ValueError(
                    f"{case.case_id} requires exactly two expert annotators for Cohen's kappa"
                )
            first, second = case.expert_annotations
            for topic in sorted(set(first.labels) & set(second.labels)):
                labels = [first.labels[topic], second.labels[topic]]
                label_topics += 1
                disagreement_topics += int(len(set(labels)) > 1)
                categorical_pairs.append((labels[0], labels[1]))

        return EvaluationReport(
            case_count=len(cases),
            segment_type_accuracy=segment_hits / segment_total if segment_total else 0.0,
            mean_beat_timing_iou=sum(timing_scores) / len(timing_scores) if timing_scores else 0.0,
            evidence_reference_integrity=evidence_valid / evidence_total if evidence_total else 1.0,
            invalid_evidence_references=invalid_references,
            annotator_disagreement_rate=(
                disagreement_topics / label_topics if label_topics else 0.0
            ),
            categorical_cohen_kappa=cohen_kappa(categorical_pairs),
            external_api_calls=boundary.external_call_attempts,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the offline diagnosis evaluation harness")
    parser.add_argument("fixture", type=Path)
    args = parser.parse_args()
    fixture = load_fixture(args.fixture)
    report = EvaluationHarness().evaluate(fixture.cases)
    print(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
