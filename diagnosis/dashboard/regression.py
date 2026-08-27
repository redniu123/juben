"""Versioned regression-sample management for user rewrite feedback."""

from __future__ import annotations

import hashlib
from collections import defaultdict

from diagnosis.dashboard.models import RegressionSampleRevision, RegressionStatus
from diagnosis.rewriting.models import FeedbackDecision, FeedbackEntry
from diagnosis.schemas import Provenance, ProvenanceSource


class RegressionConflict(RuntimeError):
    """Raised when a regression sample update uses a stale revision."""


class RegressionSampleRegistry:
    """In-memory reference registry; persistence is intentionally out of Phase 4."""

    def __init__(self, *, source_document_checksum: str, eligible_candidate_ids: set[str]) -> None:
        self._source_checksum = source_document_checksum
        self._eligible_candidate_ids = set(eligible_candidate_ids)
        self._history: dict[str, list[RegressionSampleRevision]] = defaultdict(list)

    def queue_from_feedback(
        self,
        feedback: FeedbackEntry,
        *,
        trigger_issue_ids: list[str],
    ) -> RegressionSampleRevision:
        if feedback.candidate_id not in self._eligible_candidate_ids:
            raise KeyError(f"feedback references unknown or ineligible candidate: {feedback.candidate_id}")
        if feedback.decision != FeedbackDecision.REJECT:
            raise ValueError("only rejected candidate feedback can create a regression sample")
        if not trigger_issue_ids:
            raise ValueError("regression samples require at least one trigger issue")
        sample_key = hashlib.sha256(
            f"{self._source_checksum}:{feedback.candidate_id}:{feedback.id}".encode("utf-8")
        ).hexdigest()[:20]
        if self._history[sample_key]:
            raise ValueError(f"feedback already queued as regression sample: {feedback.id}")
        revision_id = f"regression:{sample_key}:r1"
        sample = RegressionSampleRevision(
            id=revision_id,
            sample_key=sample_key,
            source_document_checksum=self._source_checksum,
            candidate_id=feedback.candidate_id,
            feedback_id=feedback.id,
            reason=feedback.reason,
            trigger_issue_ids=list(dict.fromkeys(trigger_issue_ids)),
            status=RegressionStatus.QUEUED,
            actor_id=feedback.actor_id,
            revision=1,
            provenance=Provenance(
                id=f"prov:{revision_id}",
                source_type=ProvenanceSource.HUMAN_CORRECTION,
                source_id=feedback.id,
                actor_id=feedback.actor_id,
                method="queue_regression_from_rejected_feedback",
                parent_revision_ids=[feedback.id],
                metadata={"sample_key": sample_key},
            ),
        )
        self._history[sample_key].append(sample)
        return sample.model_copy(deep=True)

    def set_status(
        self,
        revision_id: str,
        *,
        status: RegressionStatus | str,
        actor_id: str,
        expected_revision: int,
    ) -> RegressionSampleRevision:
        current = self._find_revision(revision_id)
        history = self._history[current.sample_key]
        latest = history[-1]
        if expected_revision != latest.revision:
            raise RegressionConflict(
                f"stale regression revision: expected {expected_revision}, current {latest.revision}"
            )
        clean_actor = actor_id.strip()
        if not clean_actor:
            raise ValueError("regression status actor is required")
        next_status = RegressionStatus(status)
        allowed = {
            RegressionStatus.QUEUED: {RegressionStatus.ACTIVE},
            RegressionStatus.ACTIVE: {RegressionStatus.RESOLVED},
            RegressionStatus.RESOLVED: set(),
        }
        if next_status not in allowed[latest.status]:
            raise ValueError(f"invalid regression status transition: {latest.status.value} -> {next_status.value}")
        next_revision = latest.revision + 1
        next_id = f"regression:{latest.sample_key}:r{next_revision}"
        updated = RegressionSampleRevision(
            **latest.model_dump(
                exclude={"id", "status", "actor_id", "revision", "previous_revision_id", "provenance"}
            ),
            id=next_id,
            status=next_status,
            actor_id=clean_actor,
            revision=next_revision,
            previous_revision_id=latest.id,
            provenance=Provenance(
                id=f"prov:{next_id}",
                source_type=ProvenanceSource.HUMAN_CORRECTION,
                source_id=latest.sample_key,
                actor_id=clean_actor,
                method="update_regression_sample_status",
                parent_revision_ids=[latest.id],
                metadata={"status": RegressionStatus(status).value},
            ),
        )
        history.append(updated)
        return updated.model_copy(deep=True)

    def history(self, sample_key: str) -> list[RegressionSampleRevision]:
        if sample_key not in self._history:
            raise KeyError(f"unknown regression sample: {sample_key}")
        return [revision.model_copy(deep=True) for revision in self._history[sample_key]]

    def current(self) -> list[RegressionSampleRevision]:
        return [history[-1].model_copy(deep=True) for history in self._history.values() if history]

    def _find_revision(self, revision_id: str) -> RegressionSampleRevision:
        for history in self._history.values():
            for revision in history:
                if revision.id == revision_id:
                    return revision
        raise KeyError(f"unknown regression revision: {revision_id}")
