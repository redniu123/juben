# Diagnosis V3 through Phase 5B trial infrastructure and leased offline worker

This package is the isolated Phase 0.5 / Phase 1 foundation, the Phase 2
evidence-diagnosis vertical slice, the Phase 3 constrained rewrite loop, and
the Phase 4 dashboard read model, Phase 5A authorized Case Intake, and the
Phase 5B offline real-outcome trial infrastructure. It intentionally
does not import `main.py`, any Juben agent, or an external model client.

Included:

- Codebook v0.1 with comprehension, experience, and guardrail anchors;
- strict `ViewerState`, `ScriptSegment`, `ContentBeat`, `DiagnosisClaim`,
  confidence, disagreement, fact, time-range, and provenance schemas;
- fail-closed timing aliases: a nested `timing` value cannot disagree with
  `timing_range_sec` or `timing_confidence`, and alias-only corrections rebuild
  the canonical range while preserving its source metadata;
- an optimistic-concurrency correction ledger for segment, beat, time, and fact
  corrections with immutable revision history;
- development and checksum-frozen blind fixtures;
- a replay-only L1 evaluation harness that requires exactly two independent
  annotators, blocks network activity and model-provider imports at runtime, and
  reports observed external-call attempts rather than a hard-coded value;
- a deterministic Phase 2 pipeline with five isolated expert perspectives,
  adversarial review, evidence-only aggregation, and an explicit
  observation → interpretation → risk → action → verification chain;
- consensus, disagreement, alternative explanations, uncalibrated confidence,
  provenance, and at most three prioritized bottlenecks without a product score.
- a Phase 3 rewrite loop that requires human-confirmed canon/style locks,
  creates conservative, balanced, high-stimulus, and keep-original candidates,
  marks generated facts, fails closed on lock/continuity violations, and only
  sends eligible candidates into anonymous dimension-specific A/B comparisons;
- bidirectional comparison passes that swap A/B order while keeping generator
  and comparator contexts isolated, plus an append-only human accept/reject
  feedback ledger with optimistic concurrency;
- a Phase 4 dashboard projection for Viewer State timelines, evidence/risk
  windows, consensus/disagreement, versioned evaluation results, feedback, and
  versioned regression samples without manufacturing a product score;
- a dependency-free self-contained HTML dashboard renderer with escaped domain
  content, responsive layout, and no dependency on the legacy frontend build.
- a strict `CaseCard` 5A.1 schema covering source, capture time, content type,
  original excerpt/summary, attributed reviewer claims, evidence locations,
  rewrite operations, before/after material, strengths, weaknesses, unknowns,
  performance data, transferable mechanisms, rejected surface patterns,
  provenance, authorization, anonymization, and E1/rule status;
- frozen canonical Case Card checksums plus per-artifact SHA-256 and source-bundle
  verification, exact case-root resolution, traversal blocking, duplicate case
  and duplicate source-bundle rejection;
- two authorized E1 fixtures: case one is a prompt/format example and false
  millisecond-precision counterexample; case two preserves the local original
  media, synchronized breakdown table, thumbnails, and observation versus
  interpretation presentation mechanism without treating its filename as data;
- an offline candidate-learning and regression queue that emits only
  `hypothesis` / `case_only` candidates and permanently fails closed on automatic
  Codebook promotion;
- a strict Phase 5B.2 frozen-trial contract for authorization, anonymization,
  metric definitions, observation windows, pseudonymous publication records,
  ordinary/failure controls, comparison plans, human review, source artifacts,
  and prohibited automatic claims;
- a draft-finalization CLI that hashes authorized local files, reconciles every
  submitted metric with an exact row in a canonical CSV export, and emits a
  checksum-frozen manifest without uploading or overwriting source data;
- a fail-closed comparability audit for account, content type, genre, duration,
  traffic source, paid traffic, publication gap, and declared confounders;
- bounded descriptive deltas and Wilson 95% intervals for rate metrics, with
  blocked interpretation when scope does not match and no automatic causal
  claim, platform threshold, genre Profile, product score, or rule promotion;
- safe JSON and escaped standalone HTML trial reports plus append-only SQLite
  persistence that rejects reuse of a trial id for different frozen content;
- an isolated application service that persists Phase 2 → Phase 3 → Phase 4
  requests and `queued → running → completed/failed/dead_letter` runs in SQLite, enforces
  optimistic versions, and validates stored JSON back into domain contracts;
- an atomic one-run offline worker with worker/attempt identities, UTC leases,
  heartbeat renewal, version-plus-attempt fencing, bounded expired-lease
  recovery, an immutable attempt ledger, dead-letter termination, and audited
  local manual requeue;
- a `PRAGMA user_version` SQLite migration that upgrades the pre-lease run table
  without rebuilding it, preserves old queued/completed/failed rows, and turns
  an old orphaned running row into a recoverable legacy attempt;
- a standalone FastAPI factory with queued run creation/status/artifact/dashboard
  endpoints. It does not import the legacy `apis` package or any model provider.

Document and report validation fails closed on duplicate/dangling IDs, causal
claims without both E5 evidence and a resolvable Segment/Beat reference,
aggregator-invented evidence, mismatched reviewer/status records, or Findings
that are dropped or aggregated more than once. Provider imports are blocked even
when the module was already cached before entering the offline boundary. The
reference report is byte-stable across fresh parses of the same input fixture;
missing input provenance UUIDs/timestamps are normalized only in the embedded
report snapshot.

Phase 2 v0.1 rules deliberately cover only directly observable structural
conditions:

1. the opening observation window has no trackable goal, choice, stakes,
   prediction, or open question;
2. adjacent Beats leave the viewing task unchanged and add no structural
   progress dimension;
3. an open loop is not closed within the supplied document boundary.

These rules produce E1 content evidence and risk hypotheses, not retention
predictions. The counter-reviewer always tests necessary setup, aesthetic pause,
character work, and cross-episode suspense as alternatives. A disagreement is
preserved for human confirmation instead of being resolved by majority vote.

Run the focused verification from the repository root:

```powershell
# Phase 0.5: Codebook, confidence/disagreement, fixtures, offline harness
python -m unittest discover -s tests\unit\diagnosis -p "test_codebook.py" -v
python -m unittest discover -s tests\unit\diagnosis -p "test_evaluation.py" -v
python -m diagnosis.evaluation.harness tests\fixtures\diagnosis\development\minimal_v0_1.json
python -m diagnosis.evaluation.harness tests\fixtures\diagnosis\blind\frozen_v0_1.json

# Phase 1: structured document, timing, facts, corrections, provenance
python -m unittest discover -s tests\unit\diagnosis -p "test_schemas.py" -v
python -m unittest discover -s tests\unit\diagnosis -p "test_corrections.py" -v

# Phase 2: deterministic evidence-diagnosis MVP
python -m unittest discover -s tests\unit\diagnosis -p "test_diagnostic_mvp.py" -v
python -m diagnosis.mvp.pipeline tests\fixtures\diagnosis\phase2\explicit_issues_v0_1.json

# Phase 3: constrained rewrite, blind swapped comparison, human feedback
python -m unittest discover -s tests\unit\diagnosis -p "test_rewriting.py" -v
python -m diagnosis.rewriting.pipeline tests\fixtures\diagnosis\phase3\constrained_rewrite_v0_1.json

# Phase 4: dashboard projection and regression-sample management
python -m unittest discover -s tests\unit\diagnosis -p "test_dashboard.py" -v
python -m diagnosis.dashboard.pipeline `
  tests\fixtures\diagnosis\phase3\constrained_rewrite_v0_1.json `
  --evaluation-fixture tests\fixtures\diagnosis\development\minimal_v0_1.json

# Phase 5A: authorized case intake and candidate learning (offline only)
python -m unittest discover -s tests\unit\diagnosis -p "test_case_intake.py" -v
python -m diagnosis.case_intake.pipeline tests\fixtures\diagnosis\phase5a\cards

# Phase 5B: finalize a draft from authorized local metric-export CSV files
python -m unittest discover -s tests\unit\diagnosis -p "test_calibration.py" -v
python -m diagnosis.calibration.prepare `
  phase5b_trial_draft.json `
  --source-root authorized_trial_data > phase5b_trial_frozen.json

# Audit the frozen trial, persist it locally, and render safe reports
python -m diagnosis.calibration.pipeline `
  phase5b_trial_frozen.json `
  --source-root authorized_trial_data `
  --database phase5b_trials.sqlite3 > phase5b_report.json
python -m diagnosis.calibration.pipeline `
  phase5b_trial_frozen.json `
  --source-root authorized_trial_data `
  --format html > phase5b_report.html

# Application slice: persisted Phase 2 → 3 → 4 workflow and standalone HTTP API
python -m unittest discover -s tests\unit\diagnosis -p "test_application.py" -v
python -m uvicorn diagnosis.web.app:create_app --factory --host 127.0.0.1 --port 8000

# Offline worker slice: atomically process one queued run from the same database
python -m unittest discover -s tests\unit\diagnosis -p "test_worker.py" -v
python -m unittest discover -s tests\unit\diagnosis -p "test_worker_recovery.py" -v
python -m diagnosis.application.worker `
  --database diagnosis_runs.sqlite3 `
  --worker-id worker-local-001 `
  --lease-seconds 300 `
  --max-recovery-attempts 2

# Render the same validated snapshot as a standalone dashboard page
python -m diagnosis.dashboard.pipeline `
  tests\fixtures\diagnosis\phase3\constrained_rewrite_v0_1.json `
  --evaluation-fixture tests\fixtures\diagnosis\development\minimal_v0_1.json `
  --format html > phase4_dashboard.html

# Complete isolated diagnosis verification
python -m unittest discover -s tests\unit\diagnosis -p "test_*.py" -v
python -m compileall -q diagnosis tests\unit\diagnosis
```

The harness metrics are evaluation measurements, not product-facing quality or
retention scores. Blind fixtures fail closed when their content checksum changes.

Known limits: these implementations are offline references, not LLM or
production orchestration integrations. Phase 3 produces deterministic structural
candidates rather than publish-ready creative copy. Phase 4 provides a stable
JSON read model and standalone HTML renderer, not an integration into the legacy
frontend (whose production build was already broken at the audited baseline).
The HTTP service and offline worker are separate local processes. The worker
claims one queued or expired-leased run per invocation. It has no daemon loop,
distributed queue, multi-host database coordination, authentication, upload
ingestion, or request-size policy. Heartbeats are an explicit API boundary, not
a background thread. This therefore remains a local integration boundary rather
than an internet-facing deployment. See
`docs/diagnosis/V3_WORKER_RECOVERY_ACCEPTANCE.md` for the lease, fencing,
migration, dead-letter, and manual-requeue contract.
The system does not infer
subtext, hidden motives, visual performance quality, or platform outcomes. The
causality and audiovisual experts intentionally return no automated findings
until suitable semantic methods and expert calibration exist.
`product_total_score` is fixed to `null`.

Phase 5A reads only the two explicitly authorized local roots and does not call,
upload to, or connect to Douyin or any other platform. Its E1 cards do not alter
the Codebook or core Phase 2/4 rule meanings. In particular, the phrase
`600万人点赞` in a filename is recorded as unverified and `performance_data`
remains `null`; 3-second contact-sheet samples are never represented with finer
than 3-second temporal resolution.

Phase 5B trial infrastructure is implemented, but no real calibration result is
claimed because no authorized real publication-outcome submission has been
supplied. The pipeline accepts only checksum-frozen, locally authorized and
anonymized data; reconciles each metric against its exact CSV row; audits
comparison scope and confounders; and reports unmet gates. Synthetic fixtures
remain `contract_validation_only`. Real submissions remain `descriptive_only`
or `blocked` until source verification, comparable versions, ordinary and
failure controls, multiple independent case comparisons, and attributed human
confirmation are present. Even `human_review_ready` never enables automatic
rule promotion. See `docs/diagnosis/V3_PHASE5B_TRIAL_ACCEPTANCE.md`.
