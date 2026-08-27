# V3 application-service acceptance

## Scope

This slice turns the existing offline domain phases into a runnable local
application boundary. It intentionally remains isolated from the legacy Juben
entry point, frontend, providers, and deployment configuration.

The service accepts a validated `RewriteRequest`, then executes and persists:

1. Phase 2 deterministic evidence diagnosis;
2. Phase 3 constrained rewrite and blind comparisons;
3. Phase 4 dashboard projection and safe standalone HTML.

## Persistence contract

Each analysis run has a UUID, canonical request SHA-256, source-document
SHA-256, timestamps, status, and optimistic version. The supported state
sequence is:

```text
queued (v1) -> running (v2) -> completed or failed (v3)
```

Completed runs retain the validated diagnosis, rewrite, and dashboard JSON.
Failed runs retain a concise error and no partial artifacts. Stale versions and
illegal transitions fail closed. `product_total_score` remains `null`.

## HTTP boundary

The standalone FastAPI factory exposes:

- `POST /diagnosis/runs` — validate, execute, and persist a run;
- `GET /diagnosis/runs/{run_id}` — retrieve status and immutable identifiers;
- `GET /diagnosis/runs/{run_id}/artifacts` — retrieve all validated artifacts;
- `GET /diagnosis/runs/{run_id}/dashboard` — retrieve escaped standalone HTML;
- `GET /health` — report `experimental-offline` mode.

The app factory imports only the isolated diagnosis packages. It does not import
legacy `main.py` or `apis`, initialize an LLM client, or connect to a platform.

## Verification

Run from the repository root:

```powershell
python -m unittest tests.unit.diagnosis.test_application -v
python -m unittest discover -s tests\unit\diagnosis -p "test_*.py" -v
python -m compileall -q diagnosis tests\unit\diagnosis
```

The application tests cover a successful full run, persisted failure state,
optimistic-version rejection, HTTP artifact retrieval, safe HTML delivery,
health state, and 404 behavior.

## Explicit non-goals

- no public deployment or authentication;
- no asynchronous worker or distributed queue;
- no upload/multipart ingestion;
- no migration into the broken legacy frontend/API graph;
- no external model or platform API;
- no calibrated retention claim, platform threshold, or product total score.
