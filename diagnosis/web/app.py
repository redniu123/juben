"""Standalone FastAPI factory for the diagnosis vertical slice."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import HTMLResponse

from diagnosis.application import (
    AnalysisArtifacts,
    AnalysisRunSummary,
    DiagnosisApplicationService,
    InvalidArtifactStateError,
    OfflineRunWorker,
    RunNotFoundError,
    SQLiteRunRepository,
)
from diagnosis.rewriting.models import RewriteRequest


def create_app(database_path: str | Path = "diagnosis_runs.sqlite3") -> FastAPI:
    """Create an app isolated from the legacy Juben API import graph."""
    repository = SQLiteRunRepository(database_path)
    service = DiagnosisApplicationService(repository)
    worker = OfflineRunWorker(service)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        repository.close()

    app = FastAPI(
        title="Juben Diagnosis V3",
        version="0.4.0-experimental",
        description=(
            "Evidence-bound Phase 2/3/4 workflow with leased offline workers. "
            "Experimental: no calibrated product total score and no external "
            "provider integration."
        ),
        lifespan=lifespan,
    )
    app.state.diagnosis_repository = repository
    app.state.diagnosis_service = service
    app.state.diagnosis_worker = worker

    @app.post(
        "/diagnosis/runs",
        response_model=AnalysisRunSummary,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def create_run(request: RewriteRequest) -> AnalysisRunSummary:
        return service.submit(request)

    @app.get("/diagnosis/runs/{run_id}", response_model=AnalysisRunSummary)
    def get_run(run_id: str) -> AnalysisRunSummary:
        try:
            return service.get_run(run_id)
        except RunNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found") from exc

    @app.get("/diagnosis/runs/{run_id}/artifacts", response_model=AnalysisArtifacts)
    def get_artifacts(run_id: str) -> AnalysisArtifacts:
        try:
            return service.get_artifacts(run_id)
        except RunNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found") from exc
        except InvalidArtifactStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @app.get("/diagnosis/runs/{run_id}/dashboard", response_class=HTMLResponse)
    def get_dashboard(run_id: str) -> HTMLResponse:
        try:
            return HTMLResponse(service.get_dashboard_html(run_id))
        except RunNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found") from exc
        except InvalidArtifactStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @app.get("/health")
    def health() -> dict[str, str]:
        return {
            "status": "ok",
            "mode": "experimental-offline",
            "execution": "external-worker",
        }

    return app
