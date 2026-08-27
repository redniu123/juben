"""End-to-end orchestration for the leased offline diagnosis application."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Callable
from uuid import uuid4

from pydantic import ValidationError

from diagnosis.application.models import (
    DEFAULT_MAX_RECOVERY_ATTEMPTS,
    AnalysisArtifacts,
    AnalysisAttemptRecord,
    AnalysisRunRecord,
    AnalysisRunSummary,
    RunAuditEvent,
    RunStatus,
    WorkerClaim,
)
from diagnosis.application.repository import (
    RunConflictError,
    SQLiteRunRepository,
    StaleWorkerError,
)
from diagnosis.dashboard.html import render_dashboard_html
from diagnosis.dashboard.models import DashboardSnapshot, ModelEvaluationRun
from diagnosis.dashboard.projector import DashboardProjector
from diagnosis.mvp import DeterministicDiagnosticMVP
from diagnosis.mvp.models import DiagnosticMVPReport
from diagnosis.rewriting import DeterministicRewriteLoop
from diagnosis.rewriting.models import RewriteReport, RewriteRequest
from diagnosis.rewriting.pipeline import source_document_checksum


DEFAULT_LEASE_SECONDS = 300


class AnalysisRunExecutionError(RuntimeError):
    def __init__(self, run_id: str, cause: Exception) -> None:
        self.run_id = run_id
        self.cause = cause
        super().__init__(f"analysis run {run_id} failed: {cause}")


class DiagnosisApplicationService:
    """Run Phase 2/3/4 with persisted attempts and lease fencing."""

    def __init__(
        self,
        repository: SQLiteRunRepository,
        *,
        clock: Callable[[], datetime] | None = None,
        id_factory: Callable[[], str] | None = None,
        attempt_id_factory: Callable[[], str] | None = None,
        event_id_factory: Callable[[], str] | None = None,
        default_max_recovery_attempts: int = DEFAULT_MAX_RECOVERY_ATTEMPTS,
    ) -> None:
        if default_max_recovery_attempts < 0:
            raise ValueError("default_max_recovery_attempts must be non-negative")
        self.repository = repository
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._id_factory = id_factory or (lambda: str(uuid4()))
        self._attempt_id_factory = attempt_id_factory or (lambda: str(uuid4()))
        self._event_id_factory = event_id_factory or (lambda: str(uuid4()))
        self.default_max_recovery_attempts = default_max_recovery_attempts
        self.last_claim: WorkerClaim | None = None

    def submit_and_run(
        self,
        request: RewriteRequest,
        *,
        evaluation_runs: list[ModelEvaluationRun] | None = None,
    ) -> AnalysisRunSummary:
        """Compatibility helper that still yields queued/v1 → running/v2 → terminal/v3."""
        queued = self.submit(request)
        now = self._now()
        claim = self.repository.claim_run(
            queued.run_id,
            worker_id=f"sync-worker-{queued.run_id}",
            attempt_id=self._attempt_id_factory(),
            now=now,
            lease_expires_at=now + timedelta(seconds=DEFAULT_LEASE_SECONDS),
            max_recovery_attempts=self.default_max_recovery_attempts,
        )
        assert claim is not None
        self.last_claim = claim
        return self._execute_claim(claim, evaluation_runs=evaluation_runs)

    def submit(self, request: RewriteRequest) -> AnalysisRunSummary:
        """Persist a validated request without accepting anonymous retry settings."""
        payload = request.model_dump(mode="json")
        record = self.repository.create(
            run_id=self._id_factory(),
            request_checksum=_request_checksum(payload),
            source_document_checksum=source_document_checksum(request.source_document),
            request_payload=payload,
            created_at=self._now(),
            max_recovery_attempts=self.default_max_recovery_attempts,
        )
        return AnalysisRunSummary.from_record(record)

    def run_next(
        self,
        *,
        worker_id: str = "offline-worker",
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        max_recovery_attempts: int | None = None,
        attempt_id: str | None = None,
        evaluation_runs: list[ModelEvaluationRun] | None = None,
    ) -> AnalysisRunSummary | None:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        now = self._now()
        claim = self.repository.claim_next(
            worker_id=worker_id,
            attempt_id=attempt_id or self._attempt_id_factory(),
            now=now,
            lease_expires_at=now + timedelta(seconds=lease_seconds),
            max_recovery_attempts=(
                self.default_max_recovery_attempts
                if max_recovery_attempts is None
                else max_recovery_attempts
            ),
        )
        self.last_claim = claim
        if claim is None:
            return None
        if claim.disposition == "dead_letter":
            return AnalysisRunSummary.from_record(claim.run)
        return self._execute_claim(claim, evaluation_runs=evaluation_runs)

    def _execute_claim(
        self,
        claim: WorkerClaim,
        *,
        evaluation_runs: list[ModelEvaluationRun] | None = None,
    ) -> AnalysisRunSummary:
        try:
            request = _validated_stored_request(claim.run)
            diagnosis = DeterministicDiagnosticMVP().analyze(request.source_document)
            rewrite = DeterministicRewriteLoop().run(request)
            dashboard = DashboardProjector().build(
                document=request.source_document,
                diagnosis=diagnosis,
                rewrite=rewrite,
                evaluation_runs=evaluation_runs or [],
            )
            external_calls = (
                diagnosis.external_api_calls
                + rewrite.external_api_calls
                + dashboard.external_api_calls
            )
        except (RunConflictError, StaleWorkerError):
            raise
        except Exception as exc:
            observed_attempts = int(getattr(exc, "external_call_attempts", 0))
            safe_message = _safe_error_message(exc)
            try:
                self.repository.fail_attempt(
                    **_claim_fence(claim),
                    now=self._now(),
                    error_class=type(exc).__name__,
                    error_message=safe_message,
                    terminal_reason=_terminal_reason(exc),
                    external_api_calls=observed_attempts,
                )
            except (RunConflictError, StaleWorkerError):
                # The lease/fence conflict is the authoritative outcome. A stale
                # worker must never overwrite the new owner's state as failed.
                raise
            raise AnalysisRunExecutionError(claim.run.run_id, exc) from exc

        # Keep the fenced completion outside the business-exception handler so
        # optimistic or stale-worker failures are never masked by a second write.
        completed = self.repository.complete_attempt(
            **_claim_fence(claim),
            now=self._now(),
            diagnosis_payload=diagnosis.model_dump(mode="json"),
            rewrite_payload=rewrite.model_dump(mode="json"),
            dashboard_payload=dashboard.model_dump(mode="json"),
            external_api_calls=external_calls,
        )
        return AnalysisRunSummary.from_record(completed)

    def heartbeat(
        self,
        *,
        run_id: str,
        attempt_id: str,
        worker_id: str,
        fencing_token: int,
        expected_version: int,
        lease_seconds: int,
    ) -> WorkerClaim:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        now = self._now()
        return self.repository.heartbeat(
            run_id=run_id,
            attempt_id=attempt_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
            expected_version=expected_version,
            now=now,
            lease_expires_at=now + timedelta(seconds=lease_seconds),
        )

    def requeue(
        self,
        *,
        run_id: str,
        actor_id: str,
        reason: str,
        expected_version: int,
        provenance: str,
    ) -> AnalysisRunSummary:
        record = self.repository.requeue(
            run_id,
            actor_id=actor_id,
            reason=reason,
            expected_version=expected_version,
            provenance=provenance,
            updated_at=self._now(),
            event_id=self._event_id_factory(),
        )
        return AnalysisRunSummary.from_record(record)

    def get_run(self, run_id: str) -> AnalysisRunSummary:
        return AnalysisRunSummary.from_record(self.repository.get(run_id))

    def get_attempt(self, attempt_id: str) -> AnalysisAttemptRecord:
        return self.repository.get_attempt(attempt_id)

    def list_attempts(self, run_id: str) -> list[AnalysisAttemptRecord]:
        return self.repository.list_attempts(run_id)

    def list_audit_events(self, run_id: str) -> list[RunAuditEvent]:
        return self.repository.list_audit_events(run_id)

    def get_artifacts(self, run_id: str) -> AnalysisArtifacts:
        record = self.repository.get(run_id)
        if record.status != RunStatus.COMPLETED:
            raise InvalidArtifactStateError(
                f"analysis run {run_id} has no completed artifacts (status={record.status.value})"
            )
        return _artifacts_from_record(record)

    def get_dashboard_html(self, run_id: str) -> str:
        return render_dashboard_html(self.get_artifacts(run_id).dashboard)

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None:
            raise ValueError("application clock must return a timezone-aware datetime")
        return value.astimezone(timezone.utc)


class OfflineRunWorker:
    """One-shot worker with an explicit identity, lease, and recovery budget."""

    def __init__(
        self,
        service: DiagnosisApplicationService,
        *,
        worker_id: str | None = None,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        max_recovery_attempts: int = DEFAULT_MAX_RECOVERY_ATTEMPTS,
        attempt_id_factory: Callable[[], str] | None = None,
    ) -> None:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        if max_recovery_attempts < 0:
            raise ValueError("max_recovery_attempts must be non-negative")
        self.service = service
        self.worker_id = worker_id or f"worker-{uuid4()}"
        if not self.worker_id.strip():
            raise ValueError("worker_id must be non-empty")
        self.lease_seconds = lease_seconds
        self.max_recovery_attempts = max_recovery_attempts
        self._attempt_id_factory = attempt_id_factory or (lambda: str(uuid4()))
        self.last_claim: WorkerClaim | None = None

    def run_once(self) -> AnalysisRunSummary | None:
        summary = self.service.run_next(
            worker_id=self.worker_id,
            lease_seconds=self.lease_seconds,
            max_recovery_attempts=self.max_recovery_attempts,
            attempt_id=self._attempt_id_factory(),
        )
        self.last_claim = self.service.last_claim
        return summary


class InvalidArtifactStateError(RuntimeError):
    pass


def _claim_fence(claim: WorkerClaim) -> dict[str, object]:
    return {
        "run_id": claim.run.run_id,
        "attempt_id": claim.attempt.attempt_id,
        "worker_id": claim.attempt.worker_id,
        "fencing_token": claim.attempt.fencing_token,
        "expected_version": claim.run.version,
    }


def _terminal_reason(exc: Exception) -> str:
    message = str(exc).lower()
    if "checksum mismatch" in message:
        return "data_integrity_failure"
    if isinstance(exc, ValidationError):
        return "input_validation_failure"
    if "offline" in message or "network" in message or "socket" in message:
        return "offline_boundary_violation"
    return "business_failure"


def _safe_error_message(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "stored RewriteRequest failed schema validation"
    compact = " ".join(str(exc).split())
    return compact[:500] or "analysis execution failed without an error message"


def _request_checksum(payload: dict[str, object]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validated_stored_request(record: AnalysisRunRecord) -> RewriteRequest:
    if _request_checksum(record.request_payload) != record.request_checksum:
        raise ValueError("stored request checksum mismatch")
    request = RewriteRequest.model_validate(record.request_payload)
    if source_document_checksum(request.source_document) != record.source_document_checksum:
        raise ValueError("stored source document checksum mismatch")
    return request


def _artifacts_from_record(record: AnalysisRunRecord) -> AnalysisArtifacts:
    assert record.diagnosis_payload is not None
    assert record.rewrite_payload is not None
    assert record.dashboard_payload is not None
    return AnalysisArtifacts(
        run=AnalysisRunSummary.from_record(record),
        diagnosis=DiagnosticMVPReport.model_validate(record.diagnosis_payload),
        rewrite=RewriteReport.model_validate(record.rewrite_payload),
        dashboard=DashboardSnapshot.model_validate(record.dashboard_payload),
    )
