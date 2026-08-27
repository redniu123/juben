import unittest

from diagnosis.corrections import CorrectionLedger, RevisionConflict
from diagnosis.schemas import ContentBeat, Provenance, ScriptSegment, TimeRange, ViewerState


class CorrectionLedgerTests(unittest.TestCase):
    def setUp(self):
        self.ledger = CorrectionLedger()
        self.segment = ScriptSegment(
            id="seg-001",
            order=0,
            segment_type="dialogue",
            speaker="林夏",
            text="我同意退婚。",
            char_start=0,
            char_end=7,
            timing=TimeRange(start_sec=0.0, end_sec=2.0, source="estimated"),
            provenance=Provenance(
                source_type="deterministic_parser",
                source_id="script-v1",
            ),
        )

    @staticmethod
    def _viewer_state(**overrides):
        values = {
            "knows": ["林夏被要求退婚"],
            "infers": [],
            "expects": ["林夏会作出选择"],
            "cares_about": ["她是否保住尊严"],
            "open_questions": ["她如何回应"],
            "emotional_state": ["紧张"],
            "perceived_stakes": ["公开受辱"],
            "cognitive_load": "low",
        }
        values.update(overrides)
        return ViewerState(**values)

    def test_human_correction_creates_revision_and_preserves_history(self):
        first = self.ledger.register("segment", self.segment)
        second = self.ledger.correct(
            entity_type="segment",
            entity_id="seg-001",
            expected_version=1,
            patch={
                "timing": {
                    "start_sec": 0.0,
                    "end_sec": 1.4,
                    "source": "user_supplied",
                    "confidence": "high",
                    "uncertainty_reasons": [],
                }
            },
            actor_id="expert-1",
            reason="按分镜时间码修正",
        )

        self.assertEqual(first.version, 1)
        self.assertEqual(second.version, 2)
        self.assertEqual(second.supersedes_revision_id, first.revision_id)
        self.assertEqual(second.value.timing.end_sec, 1.4)
        self.assertEqual(second.provenance.source_type, "human_correction")
        self.assertEqual(second.provenance.actor_id, "expert-1")
        self.assertEqual(self.ledger.history("segment", "seg-001")[0].value.timing.end_sec, 2.0)

    def test_segment_timing_alias_correction_is_applied_not_silently_overwritten(self):
        self.ledger.register("segment", self.segment)
        corrected = self.ledger.correct(
            entity_type="segment",
            entity_id="seg-001",
            expected_version=1,
            patch={"timing_range_sec": (0.25, 1.25), "timing_confidence": "high"},
            actor_id="expert-1",
            reason="按视频帧修正",
        )

        self.assertEqual(corrected.value.timing.as_tuple(), (0.25, 1.25))
        self.assertEqual(corrected.value.timing_range_sec, (0.25, 1.25))
        self.assertEqual(corrected.value.timing.confidence, "high")

    def test_alias_timing_correction_preserves_unspecified_source_metadata(self):
        payload = self.segment.model_dump(mode="python")
        payload.pop("timing_range_sec")
        payload.pop("timing_confidence")
        payload["timing"] = {
            "start_sec": 0.0,
            "end_sec": 2.0,
            "source": "explicit_timecode",
            "confidence": "medium",
            "uncertainty_reasons": ["帧率尚待确认"],
        }
        segment = ScriptSegment.model_validate(payload)
        self.ledger.register("segment", segment)
        corrected = self.ledger.correct(
            entity_type="segment",
            entity_id="seg-001",
            expected_version=1,
            patch={"timing_range_sec": (0.1, 1.9)},
            actor_id="expert-1",
            reason="按帧边界微调",
        )

        self.assertEqual(corrected.value.timing.as_tuple(), (0.1, 1.9))
        self.assertEqual(corrected.value.timing.source, "explicit_timecode")
        self.assertEqual(corrected.value.timing.confidence, "medium")
        self.assertEqual(corrected.value.timing.uncertainty_reasons, ["帧率尚待确认"])

    def test_beat_nested_timing_correction_is_applied_not_silently_overwritten(self):
        beat = ContentBeat(
            id="beat-001",
            segment_ids=["seg-001"],
            entry_state=self._viewer_state(),
            observable_action_or_evidence=["林夏撕毁婚书"],
            exit_state=self._viewer_state(expects=["林夏将主动反击"]),
            changed_dimensions=["prediction"],
            causal_parent_beat_ids=[],
            open_loop_ids=[],
            closed_loop_ids=[],
            primary_channel="visual",
            timing=TimeRange(start_sec=0.0, end_sec=2.0, source="estimated"),
            extraction_confidence="medium",
        )
        self.ledger.register("beat", beat)
        corrected = self.ledger.correct(
            entity_type="beat",
            entity_id="beat-001",
            expected_version=1,
            patch={
                "timing": {
                    "start_sec": 0.5,
                    "end_sec": 1.5,
                    "source": "user_supplied",
                    "confidence": "high",
                    "uncertainty_reasons": [],
                }
            },
            actor_id="expert-1",
            reason="按视频帧修正",
        )

        self.assertEqual(corrected.value.timing.as_tuple(), (0.5, 1.5))
        self.assertEqual(corrected.value.timing_range_sec, (0.5, 1.5))
        self.assertEqual(corrected.value.timing_confidence, "high")

    def test_stale_correction_is_rejected(self):
        self.ledger.register("segment", self.segment)
        self.ledger.correct(
            entity_type="segment",
            entity_id="seg-001",
            expected_version=1,
            patch={"text": "退婚，我同意。"},
            actor_id="expert-1",
            reason="恢复角色语气",
        )

        with self.assertRaises(RevisionConflict):
            self.ledger.correct(
                entity_type="segment",
                entity_id="seg-001",
                expected_version=1,
                patch={"text": "过期修改"},
                actor_id="expert-2",
                reason="并发修正",
            )


if __name__ == "__main__":
    unittest.main()
