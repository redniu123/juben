import unittest

from pydantic import ValidationError

from diagnosis.schemas import (
    ConfidenceAssessment,
    ContentBeat,
    DiagnosisClaim,
    DiagnosisDocument,
    Disagreement,
    NarrativeFact,
    Provenance,
    ReviewerJudgment,
    ScriptSegment,
    TimeRange,
    ViewerState,
)


def viewer_state(**overrides):
    values = {
        "knows": ["林夏被要求当众退婚"],
        "infers": [],
        "expects": ["林夏会作出选择"],
        "cares_about": ["林夏是否保住尊严"],
        "open_questions": ["她会如何回应"],
        "emotional_state": ["紧张"],
        "perceived_stakes": ["公开受辱"],
        "cognitive_load": "low",
    }
    values.update(overrides)
    return ViewerState(**values)


class SchemaContractTests(unittest.TestCase):
    def test_time_range_rejects_reversed_bounds(self):
        with self.assertRaises(ValidationError):
            TimeRange(start_sec=4.0, end_sec=3.0, source="estimated")

    def test_segment_preserves_offsets_timing_and_provenance(self):
        segment = ScriptSegment(
            id="seg-001",
            order=0,
            segment_type="action",
            text="林夏把婚书撕成两半。",
            char_start=0,
            char_end=11,
            timing=TimeRange(
                start_sec=0.0,
                end_sec=2.5,
                source="estimated",
                confidence="medium",
                uncertainty_reasons=["动作时长来自规则估算"],
            ),
            provenance=Provenance(
                source_type="deterministic_parser",
                source_id="script-v1",
                method="line_parser_v0.1",
            ),
        )

        self.assertEqual(segment.timing.as_tuple(), (0.0, 2.5))
        self.assertEqual(segment.provenance.source_id, "script-v1")

    def test_segment_rejects_conflicting_denormalized_timing_fields(self):
        with self.assertRaisesRegex(ValidationError, "timing and timing_range_sec disagree"):
            ScriptSegment(
                id="seg-conflict",
                order=0,
                segment_type="action",
                text="林夏转身。",
                char_start=0,
                char_end=5,
                timing=TimeRange(start_sec=0.0, end_sec=1.0, source="estimated"),
                timing_range_sec=(10.0, 20.0),
                timing_confidence="low",
            )

    def test_beat_rejects_conflicting_denormalized_timing_confidence(self):
        with self.assertRaisesRegex(ValidationError, "timing and timing_confidence disagree"):
            ContentBeat(
                id="beat-conflict",
                segment_ids=["seg-001"],
                entry_state=viewer_state(),
                observable_action_or_evidence=["林夏撕毁婚书"],
                exit_state=viewer_state(expects=["林夏将主动反击"]),
                changed_dimensions=["prediction"],
                causal_parent_beat_ids=[],
                open_loop_ids=[],
                closed_loop_ids=[],
                primary_channel="visual",
                timing=TimeRange(
                    start_sec=0.0,
                    end_sec=1.0,
                    source="estimated",
                    confidence="low",
                ),
                timing_range_sec=(0.0, 1.0),
                timing_confidence="high",
                extraction_confidence="medium",
            )

    def test_segment_rejects_orphan_timing_confidence(self):
        with self.assertRaisesRegex(ValidationError, "timing aliases require a complete timing range"):
            ScriptSegment(
                id="seg-orphan-confidence",
                order=0,
                segment_type="action",
                text="林夏转身。",
                char_start=0,
                char_end=5,
                timing_confidence="high",
            )

    def test_timing_range_without_confidence_defaults_to_low_consistently(self):
        segment = ScriptSegment(
            id="seg-default-confidence",
            order=0,
            segment_type="action",
            text="林夏转身。",
            char_start=0,
            char_end=5,
            timing_range_sec=(0.0, 1.0),
        )

        self.assertEqual(segment.timing.confidence, "low")
        self.assertEqual(segment.timing_confidence, "low")
        self.assertEqual(segment.timing_range_sec, (0.0, 1.0))

    def test_beat_requires_a_viewer_state_change(self):
        state = viewer_state()
        with self.assertRaises(ValidationError):
            ContentBeat(
                id="beat-001",
                order=0,
                segment_ids=["seg-001"],
                summary="没有变化",
                entry_state=state,
                observable_action_or_evidence=["人物站立"],
                exit_state=state,
                changed_dimensions=[],
                causal_parent_beat_ids=[],
                open_loop_ids=[],
                closed_loop_ids=[],
                primary_channel="visual",
                timing=TimeRange(start_sec=0, end_sec=1, source="estimated"),
                extraction_confidence="medium",
            )

    def test_low_confidence_has_explicit_reasons(self):
        with self.assertRaises(ValidationError):
            ConfidenceAssessment(level="low", reasons=[])

    def test_causal_claim_requires_strong_real_world_evidence(self):
        with self.assertRaises(ValidationError):
            DiagnosisClaim(
                id="claim-001",
                claim_level="causal_result",
                statement="前置动作提高了留存。",
                evidence_segment_ids=["seg-001"],
                evidence_beat_ids=["beat-001"],
                evidence_grade="E1",
                alternative_explanations=[],
                counterevidence=[],
                uncertainty_reasons=[],
                confidence=ConfidenceAssessment(level="high", reasons=["脚本中可见"]),
            )

    def test_causal_claim_still_requires_locatable_evidence(self):
        with self.assertRaisesRegex(ValidationError, "must reference at least one"):
            DiagnosisClaim(
                id="claim-causal-without-evidence",
                claim_level="causal_result",
                statement="受控实验表明前置动作提高了留存。",
                evidence_segment_ids=[],
                evidence_beat_ids=[],
                evidence_grade="E5",
                alternative_explanations=[],
                counterevidence=[],
                uncertainty_reasons=[],
                confidence=ConfidenceAssessment(level="high", reasons=["受控实验"]),
            )

    def test_e5_causal_claim_with_resolvable_segment_evidence_is_valid(self):
        segment = ScriptSegment(
            id="seg-experiment",
            order=0,
            segment_type="action",
            text="林夏撕毁婚书。",
            char_start=0,
            char_end=9,
        )
        claim = DiagnosisClaim(
            id="claim-causal-valid",
            claim_level="causal_result",
            statement="受控实验表明前置动作提高了目标行为。",
            evidence_segment_ids=["seg-experiment"],
            evidence_beat_ids=[],
            evidence_grade="E5",
            alternative_explanations=[],
            counterevidence=[],
            uncertainty_reasons=[],
            confidence=ConfidenceAssessment(level="high", reasons=["受控实验"]),
        )

        document = DiagnosisDocument(segments=[segment], beats=[], claims=[claim])
        self.assertEqual(document.claims[0].evidence_grade, "E5")

    def test_document_rejects_dangling_causal_claim_evidence(self):
        claim = DiagnosisClaim(
            id="claim-causal-dangling",
            claim_level="causal_result",
            statement="受控实验表明前置动作提高了留存。",
            evidence_segment_ids=["missing-segment"],
            evidence_beat_ids=[],
            evidence_grade="E5",
            alternative_explanations=[],
            counterevidence=[],
            uncertainty_reasons=[],
            confidence=ConfidenceAssessment(level="high", reasons=["受控实验"]),
        )
        with self.assertRaisesRegex(ValidationError, "unknown segment ids"):
            DiagnosisDocument(segments=[], beats=[], claims=[claim])

    def test_document_rejects_dangling_causal_claim_beat_evidence(self):
        claim = DiagnosisClaim(
            id="claim-causal-dangling-beat",
            claim_level="causal_result",
            statement="受控实验表明前置动作提高了留存。",
            evidence_segment_ids=[],
            evidence_beat_ids=["missing-beat"],
            evidence_grade="E5",
            alternative_explanations=[],
            counterevidence=[],
            uncertainty_reasons=[],
            confidence=ConfidenceAssessment(level="high", reasons=["受控实验"]),
        )
        with self.assertRaisesRegex(ValidationError, "unknown beat ids"):
            DiagnosisDocument(segments=[], beats=[], claims=[claim])

    def test_disagreement_is_output_and_requires_human_confirmation(self):
        disagreement = Disagreement(
            id="disagreement-001",
            topic="开场说明是否为必要铺垫",
            judgments=[
                ReviewerJudgment(
                    reviewer_id="reviewer-a",
                    stance="supports",
                    rationale="建立世界规则",
                    confidence="medium",
                ),
                ReviewerJudgment(
                    reviewer_id="reviewer-b",
                    stance="opposes",
                    rationale="没有人物行动",
                    confidence="medium",
                ),
            ],
            alternative_explanations=["必要的世界观铺垫"],
        )

        self.assertEqual(disagreement.status, "disagreement")
        self.assertTrue(disagreement.requires_human_confirmation)

    def test_fact_is_evidence_bound(self):
        fact = NarrativeFact(
            id="fact-001",
            fact_type="character_knowledge",
            subject="林夏",
            predicate="knows",
            object_value="顾家伪造了婚书",
            evidence_segment_ids=["seg-003"],
            known_by=["林夏"],
            confidence=ConfidenceAssessment(level="high", reasons=["角色明确说出"]),
            provenance=Provenance(source_type="human_correction", actor_id="expert-1"),
        )
        self.assertEqual(fact.evidence_segment_ids, ["seg-003"])

    def test_document_rejects_dangling_beat_evidence(self):
        entry = viewer_state()
        exit_state = viewer_state(expects=["林夏将主动反击"])
        beat = ContentBeat(
            id="beat-001",
            segment_ids=["missing-segment"],
            entry_state=entry,
            observable_action_or_evidence=["林夏撕毁婚书"],
            exit_state=exit_state,
            changed_dimensions=["prediction"],
            causal_parent_beat_ids=[],
            open_loop_ids=["loop-001"],
            closed_loop_ids=[],
            primary_channel="visual",
            timing_range_sec=(0.0, 2.0),
            timing_confidence="medium",
            extraction_confidence="high",
        )

        with self.assertRaises(ValidationError):
            DiagnosisDocument(segments=[], beats=[beat])


if __name__ == "__main__":
    unittest.main()
