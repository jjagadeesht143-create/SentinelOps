# SentinelOps Architecture

## Vision

SentinelOps is a multi-agent incident response copilot: it detects software errors, investigates root causes, generates code patches, verifies fixes in a sandbox, and requests human approval before deployment.

**Phase 1 scope is deliberately narrow:** a reliable FastAPI backend foundation with manual log upload. No AI agents, no patch generation, no deployment. Everything in this phase works independently and is covered by tests.

## System context (Phase 1)

```
        ┌─────────────┐        HTTP         ┌────────────────────────────┐
        │  Developer   │ ──────────────────▶ │  FastAPI application        │
        │  (Swagger UI │   POST upload        │  app/main.py                │
        │   / curl /   │   GET incidents      │                            │
        │   future     │ ◀────────────────── │  ┌──────────────────────┐  │
        │   React app) │   incident JSON      │  │ routes/incidents.py  │  │
        └─────────────┘                      │  │  validate → parse →  │  │
                                             │  │  store file + row    │  │
                                             │  └──────┬──────────┬────┘  │
                                             │         │          │       │
                                             │  services/     database.py │
                                             │  log_parser    (SQLAlchemy)│
                                             │  (heuristic)       │       │
                                             │         │          ▼       │
                                             │         │    ┌───────────┐ │
                                             │         └───▶│ SQLite    │ │
                                             │  raw bytes   │ incidents │ │
                                             │      │       └───────────┘ │
                                             │      ▼                     │
                                             │  uploads/<uuid>.log        │
                                             └────────────────────────────┘
```

## Components

### FastAPI application — `backend/app/main.py`
Creates the `FastAPI` app, installs CORS middleware for future React origins (`localhost:3000`, `localhost:5173`), wires the health and incident routers, and runs `init_db()` on startup via a lifespan handler (creates tables + uploads directory).

### Configuration — `backend/app/config.py`
`pydantic-settings` `Settings` class. All values overridable via `SENTINELOPS_`-prefixed env vars or `backend/.env`. Holds the 2 MB upload limit, allowed extensions `{".log", ".txt"}`, database URL, and CORS origins. No secrets or API keys are hardcoded.

### Database — `backend/app/database.py`
SQLAlchemy 2.0 engine over SQLite (`sentinelops.db` in `backend/`), `SessionLocal`, declarative `Base`, `init_db()`, and the `get_db` FastAPI dependency. Relative SQLite paths are resolved against the backend directory so the server behaves the same regardless of the shell's working directory.

### Incident model — `backend/app/models/incident.py`

| Column | Type | Notes |
|---|---|---|
| `id` | `String(36)` PK | UUID v4 string, generated per incident |
| `filename` | `String(255)` | Sanitised original filename |
| `stored_filename` | `String(255)` | Generated unique on-disk name (`uuid hex + ext`) |
| `error_type` | `String(100)` | e.g. `NameError`, or `UnknownError` |
| `error_message` | `Text` | Most relevant exception message |
| `traceback` | `Text`, nullable | Last traceback block, when present |
| `status` | `String(50)` | `detected` on creation |
| `severity` | `String(20)` | Heuristic: `high` / `medium` / `low` |
| `created_at` | `DateTime(tz)` | UTC, set at insert |

### Schemas — `backend/app/schemas/incident.py`
Pydantic v2 models: `IncidentResponse` (the public incident shape), `IncidentListResponse`, `HealthResponse`, `RootResponse`. `IncidentResponse` is built from ORM objects (`from_attributes=True`).

### Routes

**`routes/health.py`** — `GET /health` returns `{"status": "healthy", "service": "SentinelOps", "version": ...}`.

**`routes/incidents.py`** — prefix `/api/v1/incidents`:

- `POST /upload` (`201`): the core Phase 1 flow —
  1. Sanitise the client filename (traversal stripped, unsafe chars replaced).
  2. Validate the extension against the allowlist → `400` otherwise.
  3. Read the body; reject empty (`400`) and > 2 MB (`413`) before touching disk.
  4. Decode as UTF-8 text (invalid bytes replaced). The content is **never executed**.
  5. Parse heuristically, write raw bytes to `uploads/<uuid>.<ext>`, insert the incident row, return it with its new UUID.
- `GET ""`: all incidents, newest first.
- `GET "/{incident_id}"`: one incident or `404`.

### Log parser — `backend/app/services/log_parser.py`
Pure, dependency-free, reusable service. `parse_log_content(text) -> ParsedLog`:

- Scans for `ExceptionName: message` lines (dotted names normalised); the **last** match wins, matching traceback semantics where the final exception propagated.
- Recognises the spec-required `NameError`, `TypeError`, `ValueError`, `ImportError`, `AttributeError` plus other common exceptions and custom `*Error` classes.
- `extract_traceback()` returns the last `Traceback (most recent call last):` block through its exception line.
- No identifiable exception → `UnknownError`, severity `low`, first meaningful log line as the message.
- Severity heuristic: ImportError/SyntaxError family → `high`; common runtime errors → `medium`; unknown → `low`.

> This parser is deterministic pattern matching. It does not perform, and the API does not claim, AI root-cause analysis.

## Request lifecycle (upload)

```
client ──multipart .log──▶ POST /api/v1/incidents/upload
                              │ extension? empty? size ≤ 2 MB?
                              ├─ fail ──▶ 400 / 413 (nothing stored)
                              │ pass
                              ▼
                         parse_log_content() ──▶ error_type/message/traceback/severity
                              │
                              ├─▶ uploads/<uuid4>.log   (raw bytes, unique name)
                              └─▶ INSERT incidents row   (status=detected)
                              ▼
                         201 + incident JSON (with id)
client ──GET /api/v1/incidents/{id}──▶ 200 stored incident / 404
```

## Security decisions

- **No execution:** uploaded files are bytes on disk and rows in SQLite — never imported, eval'd, or run.
- **Upload validation:** extension allowlist, 2 MB cap enforced on the actual byte count, empty/whitespace rejection, all before persistence.
- **Filename safety:** `Path(...).name` strips traversal, a regex replaces unsafe characters, on-disk names are server-generated UUIDs, and the resolved destination is verified to stay inside `uploads/`.
- **No secret exposure:** configuration comes from environment/`.env` (git-ignored); responses contain only incident data.
- **CORS:** restricted to known local frontend origins with credentials, methods and headers allowed for the future React app.

## Testing

`backend/tests/` uses pytest + FastAPI `TestClient` against the real app and database:

- `test_health.py` — homepage, health, OpenAPI/Swagger availability.
- `test_incidents.py` — upload success (`.log`/`.txt`), invalid extension, empty file, oversized (413) and exact-limit uploads, retrieval (+404), listing, filename sanitisation.
- `test_log_parser.py` — parametrised exception detection, traceback extraction, last-error-wins, no-exception logs, severity mapping.

Run: `cd backend && pytest -v`.

## Phase 2 — Diagnoser Agent (implemented)

- **Diagnoser Agent** (`backend/app/agents/`): `DiagnoserAgent` orchestrates context retrieval → provider diagnosis → schema-validated `DiagnosisResult`. Providers implement one `diagnose(context)` protocol; the shipped default is the deterministic offline rule-based provider (no API key/network). `SENTINELOPS_DIAGNOSER_PROVIDER` selects the provider; unknown names fail with 503 at diagnose time. A future LLM provider plugs in behind the same interface.
- **Context retrieval** (`services/context_retriever.py`): reads the incident's stored log from `uploads/` (falling back to incident metadata when the file is missing) and retrieves source snippets for traceback frames (`File "...", line N`) searched under `SENTINELOPS_SOURCE_ROOT` (default: repository root), confined to that root with skipped VCS/venv/upload dirs. Missing files become `missing_context` entries — never errors. Retrieved code is data, never executed.
- **Rules** (`agents/rules.py`): category per exception family (`undefined_name`, `missing_dependency`, `type_mismatch`, `invalid_value`, `missing_attribute`, `missing_key`, `index_out_of_range`, `division_by_zero`, `missing_file`, `syntax_error`, `permission_denied`, `external_failure`, `assertion_failure`, `unknown`) with extracted entities (variable/module/key/attribute/file). Confidence is deterministic: category base + bonuses for entity, traceback frames, retrieved snippet, and entity-on-failing-line confirmation, clamped to [0, 1] (unknown ≤ 0.2–0.35).
- **API**: `POST /api/v1/incidents/{id}/diagnose` (201, persists to the `diagnoses` table, transitions incident `detected` → `diagnosed`) and `GET /api/v1/incidents/{id}/diagnosis` (latest). Output includes `root_cause`, `explanation`, `evidence[]`, `primary_location`, `suggested_checks` (diagnostic checks only). **No code patches are generated** — that is Phase 3.
- **Verified live** (running server, port 9000): `POST .../diagnose` → **201 Created**; `GET .../diagnosis` → **200 OK** with the persisted diagnosis. Automated suite: 67 tests passed. See `docs/phase2-completion-report.md`.

## Phase 3 — Fixer Agent (implemented, proposals only)

- **Fixer Agent** (`backend/app/agents/fixer.py`, `fix_rules.py`): consumes an incident + its persisted latest `Diagnosis` (reusing the Phase 2 structures: category, root cause, affected file/line, evidence). Source context comes from the same source-root-confined `ContextRetriever` (read-only; a relative `../` escape in `find_source_file` was closed in this phase). Providers implement one `propose(...)` protocol; default is the deterministic offline provider selected by `SENTINELOPS_FIXER_PROVIDER`.
- **Diff policy**: a unified diff (computed in memory with `difflib`) is generated only when the failing line was actually retrieved and the fix is mechanical — currently a missing colon on a compound-statement header (ambiguous headers with unbalanced parens/continuations are refused). All other categories get a clearly labelled `suggested_fix` in words with `proposed_diff: null`; no paths, values, or code are invented.
- **Persistence/API**: new `patch_proposals` table (FK to incidents + diagnoses). `POST /api/v1/incidents/{id}/patches` (201; 404 unknown incident, 409 no diagnosis yet), `GET /api/v1/incidents/{id}/patch` (latest; distinct 404 messages), `GET /api/v1/patches/{patch_id}`. Every proposal is `status: pending_review` with `application_status: not_applied` and `verification_status: not_verified`. Proposal generation does not change incident/diagnosis state.
- **Not implemented**: human approval, patch application, sandbox execution, and verification are Phase 4+; nothing in Phase 3 edits, applies, or executes code.

## Phase 4 — Verifier Agent (implemented, isolated verification only)

- **Verifier Agent** (`backend/app/agents/verifier.py`, `verification_backends.py`, `services/patch_applier.py`): takes a Phase 3 patch ID, strictly parses/validates its unified diff (single file, relative confined path matching `affected_file`, well-formed hunks, no creations/deletions), copies only the target file + project `tests/` + test configs into a disposable temp workspace, applies the patch to the copy with context verification, and runs a fixed server-side allowlist (`py_compile`, project `pytest`) with per-command timeouts, output truncation, and a sanitised environment (no secrets). Captures argv/exit code/stdout/stderr/duration per command; workspace is always deleted afterwards.
- **Isolation honesty**: backends are `container` (Docker/Podman, `--network none`, CPU/memory limits — preferred) and `workspace` (temp copy + subprocess, labelled `workspace_only`, **not** an OS sandbox, only with `SENTINELOPS_ALLOW_WORKSPACE_ISOLATION=true`). On the current Windows machine no container runtime or Windows Sandbox exists, so `auto` fails closed: reports are `inconclusive` and nothing executes unless an operator explicitly enables workspace isolation or provides Docker.
- **Statuses/API**: `pending`/`running` transient; terminal `passed` (applied + all required checks passed in workspace), `failed` (validation/apply/check failure), `inconclusive` (no diff, missing target, isolation unavailable). New `verifications` table. `POST /api/v1/patches/{id}/verify` (201), `GET /api/v1/patches/{id}/verification`, `GET /api/v1/verifications/{id}`. Original files, incidents, diagnoses, and proposals are never modified by verification.
- **Not implemented**: human approval, production patch application, and deployment are Phase 5+.

## Phase 5 — Supervisor Agent (implemented, orchestration + human approval gate)

- **Supervisor Agent** (`backend/app/agents/supervisor.py`): calls the existing `DiagnoserAgent`, `FixerAgent`, and `VerifierAgent` directly (no duplicated diagnosis/fix/verification logic) and persists each result with the Phase 2–4 row conventions. Execution is synchronous per request; each agent step commits before the next starts, so a failure preserves all previous results. A patch is executed only inside the Phase 4 verifier — the Supervisor never runs patch content, edits sources, or deploys.
- **State machine** (server-side only, `ALLOWED_TRANSITIONS`): `pending → diagnosing → diagnosed → generating_patch → patch_generated → verifying → verified → awaiting_approval → approved | rejected`, with `verification_failed`, `failed`, and `cancelled` exits. `verified` requires the linked verification report to be exactly `passed`; `failed`/`inconclusive` verifications transition to `verification_failed` and can never be approved. Clients cannot supply states (decision requests accept only `reviewer`/`comment`, extra fields are rejected with 422).
- **Persistence**: new `workflows` table (incident/diagnosis/patch/verification links, status, stage, error, retry count, start/completion timestamps), `workflow_executions` (per-agent attempt, status, result link, error, duration), `workflow_transitions` (append-only from/to history with actor), and `workflow_approvals` (one decision per workflow via a unique constraint, linked to the exact patch + verification, with reviewer/comment/timestamp).
- **Human gate**: `POST /api/v1/workflows/{id}/approve|reject` works only from `awaiting_approval`, re-reads the linked verification (must be `passed` and belong to the workflow's patch) and refuses duplicates/conflicts with 409. The decision is recorded only — the patch proposal stays `pending_review`/`not_applied`; there is no application or deployment path.
- **Failure/retry/cancel**: missing incident/workflow → 404; agent exceptions → workflow `failed` with the failing execution and error preserved; duplicate active workflow per incident → 409; `retry` (failed/verification_failed only, capped by `SENTINELOPS_SUPERVISOR_MAX_RETRIES=3`) resumes from preserved diagnosis/patch rows (recorded as `skipped` executions) and creates a new verification report; `cancel` works only before a terminal state. `GET /api/v1/workflows/{id}/report` assembles the final incident response report (`production_patch_applied: false`, `deployed: false`).

## Phase 6 — Live monitoring, real-time updates, dashboard (implemented)

- **Live monitoring** (`services/log_monitor.py`, `models/monitoring.py`, `routes/monitoring.py`): a single asyncio poller (never per-file threads) polls only files listed in `SENTINELOPS_MONITOR_LOG_PATHS`. Each path is resolved (symlinks included) and must stay inside `SENTINELOPS_MONITOR_ALLOWED_DIRS` (default repo root + `backend/`); no API accepts a path. Per source it tracks byte offset + `(st_dev, st_ino)` identity and an in-memory partial-line buffer: size shrink → `truncation_detected`, identity change → `rotation_detected`, missing file → `file_missing` (later appearance is picked up), read failures → `read_error`; all are persisted in the new `monitoring_events` table and never stop other sources. Reads are bounded (`MONITOR_MAX_BYTES_PER_POLL`, tail-kept `MONITOR_MAX_LINES_PER_POLL`), detection reuses the Phase 1 `parse_log_content` (last error wins; INFO-only appends create nothing), and incidents are created with the upload persistence shape (generated file in `uploads/`, `detected`). A unique `dedup_fingerprint` (source + file identity + offset + content hash) makes re-polls and chunk replays create no second incident. Monitored files are opened read-only and never modified; log content is never executed; secrets are redacted (`services/redaction.py`) before storage.
- **Real-time updates** (`services/event_bus.py`, `routes/events.py`): one bounded `ConnectionManager` (100-event recent ring) behind `WS /api/v1/ws/events`, with welcome snapshot, `ping`/`pong`, idle server pings, dead-connection pruning and graceful disconnect. Existing Phase 1–5 routes emit after commit: `incident.created`, `incident.status_changed`, `diagnosis.completed`, `patch.proposed`, `verification.completed`, `workflow.progress`, `workflow.approved`, `workflow.rejected`, plus `monitoring.*`. Payloads carry ids, statuses and redacted summaries only — no raw logs, diffs, tracebacks or secrets. There is no auth layer in Phase 1–5, so the socket keeps the same posture (localhost CORS origins); this is a documented localhost limitation.
- **Dashboard APIs** (`routes/dashboard.py`, incident filters in `routes/incidents.py`): `GET /api/v1/dashboard/overview` and `/analytics` aggregate the real Phase 1–5 tables at request time (totals, open = `detected`/`diagnosed`, high-severity, `passed` verifications, `awaiting_approval` workflows, 14-day trend, severity/status/category/verification/approval distributions). `GET /api/v1/incidents` gains optional `search`/`severity`/`status`/`error_type` filters; defaults preserve Phase 1 behaviour exactly.
- **Frontend** (`frontend/`): the placeholder was replaced by the planned React 18 + Vite app (no competing frontend existed). Hash-routed pages — Overview, Live Monitoring, Incidents, AI Agent Workflow, Patch Review, Analytics — consume only the APIs above, show empty states instead of fabricated data, and maintain the WebSocket with exponential-backoff reconnect. Workflow: monitoring → incident → Supervisor (Diagnoser → Fixer → Verifier) → human approval → report, exactly as Phase 5; monitoring never auto-starts workflows, and approval still never applies or deploys.

## Future phases (not implemented)

- Production patch application and deployment remain unimplemented by design; authentication for the dashboard/WebSocket must be added before any non-localhost exposure.

Phase 1's contracts (incident shape, status lifecycle start, upload API) are designed so those phases extend rather than replace this foundation.
