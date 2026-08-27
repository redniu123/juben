"""Versioned human accept/reject feedback for Phase 3 candidates."""

from __future__ import annotations

from collections import defaultdict
from uuid import uuid4

from diagnosis.rewriting.models import FeedbackDecision, FeedbackEntry
from diagnosis.schemas import Provenance, ProvenanceSource


class FeedbackConflict(RuntimeError):
    """Raised when feedback is written against a stale candidate revision."""


class HumanFeedbackLedger:
    """Append-only, optimistic-concurrency feedback reference implementation."""

    def __init__(self, known_candidate_ids: set[str]) -> None:
        self._known_candidate_ids = set(known_candidate_ids)
        self._history: dict[str, list[FeedbackEntry]] = defaultdict(list)

    def record(
        self,
        *,
        candidate_id: str,
        decision: FeedbackDecision | str,
        reason: str,
        actor_id: str,
        expected_revision: int,
    ) -> FeedbackEntry:
        if candidate_id not in self._known_candidate_ids:
            raise KeyError(f"unknown or ineligible candidate: {candidate_id}")
        history = self._history[candidate_id]
        current_revision = len(history)
        if expected_revision != current_revision:
            raise FeedbackConflict(
                f"stale feedback revision for {candidate_id}: expected {expected_revision}, current {current_revision}"
            )
        clean_reason = reason.strip()
        if not clean_reason:
            raise ValueError("feedback reason is required")
        clean_actor = actor_id.strip()
        if not clean_actor:
            raise ValueError("feedback actor is required")
        previous = history[-1] if history else None
        entry_id = f"feedback:{uuid4()}"
        entry = FeedbackEntry(
            id=entry_id,
            candidate_id=candidate_id,
            decision=decision,
            reason=clean_reason,
            actor_id=clean_actor,
            revision=current_revision + 1,
            previous_feedback_id=previous.id if previous else None,
            provenance=Provenance(
                id=f"prov:{entry_id}",
                source_type=ProvenanceSource.HUMAN_CORRECTION,
                source_id=candidate_id,
                actor_id=clean_actor,
                method="phase3_candidate_feedback",
                parent_revision_ids=[previous.id] if previous else [],
                metadata={"decision": FeedbackDecision(decision).value},
            ),
        )
        history.append(entry)
        return entry.model_copy(deep=True)

    def history(self, candidate_id: str) -> list[FeedbackEntry]:
        if candidate_id not in self._known_candidate_ids:
            raise KeyError(f"unknown or ineligible candidate: {candidate_id}")
        return [entry.model_copy(deep=True) for entry in self._history[candidate_id]]
