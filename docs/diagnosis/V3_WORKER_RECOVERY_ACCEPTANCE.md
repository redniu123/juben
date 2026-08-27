# V3 worker lease and recovery acceptance

## Scope and safety boundary

This slice prevents a worker crash from leaving an analysis run permanently in
`running`. It remains a local, offline SQLite boundary. It does not import the
legacy `main.py` or `apis` graph, call a model provider, use HTTP or sockets,
connect to Douyin, expose a public execution/retry endpoint, or advance Phase
5B. `product_total_score` remains `null`; `external_api_calls` remains the
observed count produced by the offline phases.

## Lease, identity, attempt, and fencing

A lease is the UTC interval during which one worker attempt may heartbeat or
write a terminal result. The CLI unit is seconds; the default is 300 seconds.
All stored timestamps are timezone-aware UTC ISO-8601 strings so SQLite lexical
comparison is deterministic.

- `worker_id` identifies the worker process, not a human or authenticated user.
  The CLI safely generates one when it is omitted.
- `attempt_id` identifies one immutable execution attempt. Every queued claim
  and every expired-lease recovery creates a new attempt ledger row.
- `fencing_token` is the run version assigned when that attempt is created.
  Completion, failure, and heartbeat require the current run ID, worker ID,
  attempt ID, fencing token, and expected current run version.
- A heartbeat increments the run version but retains the attempt's fencing
  token. The caller must use the returned run version for its next write.
- Once another worker recovers the run, the old attempt is `expired`; its
  identifiers, fencing token, and old expected version cannot complete, fail,
  or renew the new owner's run. A terminal-write conflict is surfaced directly
  and is never masked by a second stale write to `failed`.

The current deterministic Phase 2/3/4 run is short and does not start a hidden
heartbeat thread. A future long-running semantic/model step must call
`DiagnosisApplicationService.heartbeat(...)` before the current lease expires,
then retain the returned run version.

## Recovery count and dead letter

`recovery_count` counts only successful takeovers of expired `running` leases.
The first claim from `queued` is not a recovery. The default
`max_recovery_attempts` is 2. The anonymous HTTP request cannot configure this
value; a local worker may set it on the first queued claim with
`--max-recovery-attempts`.

When an expired run has already consumed its recovery budget, the claiming
transaction:

1. marks the old attempt `expired` with `outcome = lease_expired`;
2. advances the run version;
3. clears the active worker and lease;
4. enters the distinct `dead_letter` run status with
   `terminal_reason = recovery_exhausted`;
5. writes a dead-letter audit event.

No new executable attempt is created in that transaction. A dead-letter run is
not selected by a normal worker and cannot return artifacts or dashboard HTML.

## Automatic recovery versus terminal errors

Only an abandoned `running` attempt whose lease expires is automatically
recoverable. A caught deterministic or integrity error is immediately written
as a terminal `failed` run and a `failed` attempt, without partial diagnosis,
rewrite, or dashboard artifacts. It is never automatically retried.

Non-retryable errors include RewriteRequest schema failures, request/source
checksum mismatches, unknown target issue IDs, invalid Canon/Style locks or
constraint confirmation, data integrity failures, blocked provider imports,
blocked network/socket attempts, and deterministic Phase 2/3/4 exceptions.
Errors store a class, a concise bounded message, an attempt outcome, a run
terminal reason, and the observed external-call-attempt count. They do not store
a traceback or duplicate the request/script in CLI output.

## Manual requeue

Manual requeue is an application-service operation only; it is deliberately not
an anonymous HTTP endpoint. It requires `run_id`, non-empty `actor_id`, non-empty
`reason`, `expected_version`, and non-empty provenance:

```python
summary = service.requeue(
    run_id="RUN_ID",
    actor_id="editor-001",
    reason="manual review approved another execution",
    expected_version=4,
    provenance="local-admin-tool",
)
```

Only `failed` and `dead_letter` runs are eligible. Requeue clears active lease
state and terminal artifacts/errors, resets the recovery count, advances the run
version, preserves every historical attempt, and appends a manual-requeue audit
event. The request and source checksums are not changed or bypassed; the next
normal worker revalidates them before execution. Queued, running, and completed
runs fail closed.

## SQLite migration

Schema version 2 uses `PRAGMA user_version`. Repository startup opens one
`BEGIN IMMEDIATE` migration transaction. A new database creates the latest run,
attempt, audit, and index schema directly. A pre-lease database receives only
idempotent `ALTER TABLE ADD COLUMN` operations plus `CREATE TABLE/INDEX IF NOT
EXISTS`; the run table and existing payloads are not rebuilt or deleted.

Old queued, completed, and failed rows remain readable. A legacy failed row gets
the explicit `legacy_failure` terminal reason. A legacy orphaned running row is
given a deterministic `legacy-worker-unknown` attempt and a lease at its stored
update time, allowing the next worker to recover it through the same bounded
lease path. Reopening the same database is idempotent. A database with a newer
unknown schema version or any failed migration closes and fails startup.

## CLI and HTTP contracts

The backward-compatible command still processes at most one run:

```powershell
python -m diagnosis.application.worker --database diagnosis_runs.sqlite3
```

Explicit configuration is available locally:

```powershell
python -m diagnosis.application.worker `
  --database diagnosis_runs.sqlite3 `
  --worker-id worker-local-001 `
  --lease-seconds 300 `
  --max-recovery-attempts 2
```

An empty queue remains exactly `{"processed": false, "run": null}`. A processed
run returns a safe run summary, final attempt summary, and a disposition that
distinguishes `completed`, `failed`, and `dead_letter`; it never includes the
request payload or script text.

`POST /diagnosis/runs` still only validates and persists `queued/v1`, returning
202. There are no public execute, worker, retry, or requeue routes. Only a
completed run can return artifacts/dashboard; queued, running, failed, and
dead-letter runs receive 409. Health remains `mode = experimental-offline` and
`execution = external-worker`.

## Verification and remaining limits

```powershell
python -m unittest tests.unit.diagnosis.test_worker_recovery -v
python -m unittest discover -s tests\unit\diagnosis -p "test_*.py" -v
python -m compileall -q diagnosis tests\unit\diagnosis
git diff --check
```

This is not an internet production deployment. It has no authentication,
distributed queue, daemon loop, background heartbeat scheduler, multi-host
database, upload/request-size policy, or automated repair of business inputs.
SQLite serializes local writers with `BEGIN IMMEDIATE`; it is not presented as
a distributed lease service. Phase 5B remains blocked on authorized,
anonymized, well-defined and comparable real publication outcomes.
