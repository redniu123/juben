"""End-to-end orchestration for the isolated diagnosis application."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Callable
from uuid import uuid4

from diagnosis.application.models import (
    AnalysisArtifacts,
    AnalysisRunRecord,
    AnalysisRunSummary,
    RunStatus,
)
from diagnosis.application.repository import SQLiteRunRepository
from diagnosis.dashboard.html import render_dashboard_html
from diagnosis.dashboard.models import DashboardSnapshot, ModelEvaluationRun
from diagnosis.dashboard.projector import DashboardProjector
from diagnosis.mvp import DeterministicDiagnosticMVP
from diagnosis.mvp.models import DiagnosticMVPReport
from diagnosis.rewriting import DeterministicRewriteLoop
from diagnosis.rewriting.models import RewriteReport, RewriteRequest
from diagnosis.rewriting.pipeline import source_document_checksum


class AnalysisRunExecutionError(RuntimeError):
    def __init__(self, run_id: str, cause: Exception) -> None:
        self.run_id = run_id
        self.cause = cause
        super().__init__(f"analysis run {run_id} failed: {cause}")


class DiagnosisApplicationService:
    """Run Phase 2, Phase 3, and Phase 4 behind one persisted boundary."""

    def __init__(
        self,
        repository: SQLiteRunRepository,
        *,
        clock: Callable[[], datetime] | None = None,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        self.repository = repository
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._id_factory = id_factory or (lambda: str(uuid4()))

    def submit_and_run(
        self,
        request: RewriteRequest,
        *,
        evaluation_runs: list[ModelEvaluationRun] | None = None,
    ) -> AnalysisRunSummary:
        """Compatibility helper that submits and executes in this process."""
        queued = self.submit(request)
        running = self.repository.transition(
            queued.run_id,
            expected_version=queued.version,
            status=RunStatus.RUNNING,
            updated_at=self._clock(),
        )
        return self._execute_running(running, evaluation_runs=evaluation_runs)

    def submit(self, request: RewriteRequest) -> AnalysisRunSummary:
        """Persist a validated request without executing analysis work."""
        payload = request.model_dump(mode="json")
        run_id = self._id_factory()
        record = self.repository.create(
            run_id=run_id,
            request_checksum=_request_checksum(payload),
            source_document_checksum=source_document_checksum(request.source_document),
            request_payload=payload,
            created_at=self._clock(),
        )
        return AnalysisRunSummary.from_record(record)

    def run_next(
        self,
        *,
        evaluation_runs: list[ModelEvaluationRun] | None = None,
    ) -> AnalysisRunSummary | None:
        """Claim and execute one queued run, or return ``None`` when idle."""
        running = self.repository.claim_next_queued(updated_at=self._clock())
        if running is None:
            return None
        return self._execute_running(running, evaluation_runs=evaluation_runs)

    def _execute_running(
        self,
        running: AnalysisRunRecord,
        *,
        evaluation_runs: list[ModelEvaluationRun] | None = None,
    ) -> AnalysisRunSummary:
        try:
            request = _validated_stored_request(running)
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
            completed = self.repository.transition(
                running.run_id,
                expected_version=running.version,
                status=RunStatus.COMPLETED,
                updated_at=self._clock(),
                diagnosis_payload=diagnosis.model_dump(mode="json"),
                rewrite_payload=rewrite.model_dump(mode="json"),
                dashboard_payload=dashboard.model_dump(mode="json"),
                external_api_calls=external_calls,
            )
        except Exception as exc:
            observed_attempts = getattr(exc, "external_call_attempts", 0)
            self.repository.transition(
                running.run_id,
                expected_version=running.version,
                status=RunStatus.FAILED,
                updated_at=self._clock(),
                error=f"{type(exc).__name__}: {exc}",
                external_api_calls=observed_attempts,
            )
            raise AnalysisRunExecutionError(running.run_id, exc) from exc
        return AnalysisRunSummary.from_record(completed)

    def get_run(self, run_id: str) -> AnalysisRunSummary:
        return AnalysisRunSummary.from_record(self.repository.get(run_id))

    def get_artifacts(self, run_id: str) -> AnalysisArtifacts:
        record = self.repository.get(run_id)
        if record.status != RunStatus.COMPLETED:
            raise InvalidArtifactStateError(
                f"analysis run {run_id} has no completed artifacts (status={record.status.value})"
            )
        return _artifacts_from_record(record)

    def get_dashboard_html(self, run_id: str) -> str:
        return render_dashboard_html(self.get_artifacts(run_id).dashboard)


class OfflineRunWorker:
    """Process queued runs without importing a model or platform client."""

    def __init__(self, service: DiagnosisApplicationService) -> None:
        self.service = service

    def run_once(self) -> AnalysisRunSummary | None:
        return self.service.run_next()


class InvalidArtifactStateError(RuntimeError):
    pass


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
