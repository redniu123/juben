# V3 application-service acceptance

## Scope

This slice turns the existing offline domain phases into a runnable local
application boundary. It intentionally remains isolated from the legacy Juben
entry point, frontend, providers, and deployment configuration.

The service accepts and persists a validated `RewriteRequest`. A separate
offline worker atomically claims one queued run, then executes and persists:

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
Queued work survives an HTTP-process restart. Claiming uses one SQLite write
transaction so two worker connections cannot claim the same run. Before domain
execution, the worker revalidates the stored request and its request/source
checksums.

## HTTP boundary

The standalone FastAPI factory exposes:

- `POST /diagnosis/runs` — validate and persist a `202 queued` run;
- `GET /diagnosis/runs/{run_id}` — retrieve status and immutable identifiers;
- `GET /diagnosis/runs/{run_id}/artifacts` — retrieve all validated artifacts;
- `GET /diagnosis/runs/{run_id}/dashboard` — retrieve escaped standalone HTML;
- `GET /health` — report `experimental-offline` mode.

The app factory imports only the isolated diagnosis packages. It does not import
legacy `main.py` or `apis`, initialize an LLM client, or connect to a platform.
Execution is deliberately not exposed as an unauthenticated HTTP endpoint. Run
one queued item from a local process with:

```powershell
python -m diagnosis.application.worker --database diagnosis_runs.sqlite3
```

The JSON result reports whether a run was processed and preserves
`external_api_calls = 0` and `product_total_score = null`.

## Verification

Run from the repository root:

```powershell
python -m unittest tests.unit.diagnosis.test_application -v
python -m unittest tests.unit.diagnosis.test_worker -v
python -m unittest discover -s tests\unit\diagnosis -p "test_*.py" -v
python -m compileall -q diagnosis tests\unit\diagnosis
```

The application and worker tests cover a successful compatibility run,
observable queued submission, atomic claiming across SQLite connections,
restart persistence, empty polling, stored-payload tamper rejection, persisted
failure without partial artifacts, CLI execution, HTTP artifact retrieval, safe
HTML delivery, health state, and 404/409 behavior.

## Explicit non-goals

- no public deployment or authentication;
- no distributed queue, worker lease, retry, or dead-letter policy;
- no upload/multipart ingestion;
- no migration into the broken legacy frontend/API graph;
- no external model or platform API;
- no calibrated retention claim, platform threshold, or product total score.
