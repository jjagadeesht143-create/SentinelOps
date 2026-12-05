# SentinelOps Backend (Phase 1 + Phase 2 + Phase 3 + Phase 4 + Phase 5 + Phase 6)

FastAPI backend with secure manual log upload, heuristic Python log parsing, SQLite incident storage, the Phase 2 Diagnoser Agent, the Phase 3 Fixer Agent (patch proposals for human review), the Phase 4 Verifier Agent (isolated workspace verification — original files never modified), the Phase 5 Supervisor Agent (orchestration with a mandatory human approval gate — approval never applies or deploys), and Phase 6 live log monitoring, WebSocket events and dashboard aggregation APIs.

## Tech stack

- **FastAPI** + **Uvicorn** — HTTP API and Swagger UI
- **SQLAlchemy 2.0** + **SQLite** — incident metadata storage
- **Pydantic v2 / pydantic-settings** — schemas and configuration
- **pytest** + **httpx** (via FastAPI `TestClient`) — tests

## Installation (Windows 11, Python 3.13, PowerShell)

From the repository root:

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

> If script execution is blocked, run once as needed:
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

## Configuration

Settings live in `app/config.py` and can be overridden with `SENTINELOPS_`-prefixed environment variables or a `.env` file (see `.env.example`). No secrets are hardcoded and no API keys are required in Phase 1.

| Variable | Default | Purpose |
|---|---|---|
| `SENTINELOPS_DATABASE_URL` | `sqlite:///./sentinelops.db` | SQLAlchemy database URL |
| `SENTINELOPS_UPLOAD_DIR` | `uploads` | Directory for stored raw logs |
| `SENTINELOPS_MAX_UPLOAD_SIZE_BYTES` | `2097152` (2 MB) | Maximum upload size |
| `SENTINELOPS_DEBUG` | `false` | Debug flag |
| `SENTINELOPS_HOST` / `SENTINELOPS_PORT` | `127.0.0.1` / `8000` | Server bind |

## Starting the backend

```powershell
cd backend
.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload --port 8000
```

- API root: http://127.0.0.1:8000/
- Health: http://127.0.0.1:8000/health
- Swagger UI: http://127.0.0.1:8000/docs
- OpenAPI JSON: http://127.0.0.1:8000/openapi.json

## API endpoints

| Method | Path | Success | Errors |
|---|---|---|---|
| `GET` | `/` | `200` service index | — |
| `GET` | `/health` | `200 {"status":"healthy",...}` | — |
| `GET` | `/docs` | `200` Swagger UI | — |
| `GET` | `/api/v1/incidents` | `200` JSON list, newest first | — |
| `GET` | `/api/v1/incidents/{incident_id}` | `200` incident | `404` unknown ID |
| `POST` | `/api/v1/incidents/upload` | `201` created incident | `400` bad extension / empty file, `413` over 2 MB |
| `POST` | `/api/v1/incidents/{incident_id}/diagnose` | `201` persisted diagnosis (Phase 2) ✅ live-verified | `404` unknown ID, `503` misconfigured provider |
| `GET` | `/api/v1/incidents/{incident_id}/diagnosis` | `200` latest diagnosis ✅ live-verified | `404` unknown ID / not diagnosed yet |
| `POST` | `/api/v1/incidents/{incident_id}/patches` | `201` patch proposal (Phase 3) | `404` unknown ID, `409` no diagnosis yet, `503` misconfigured provider |
| `GET` | `/api/v1/incidents/{incident_id}/patch` | `200` latest patch proposal | `404` unknown ID / not diagnosed / no proposal yet |
| `GET` | `/api/v1/patches/{patch_id}` | `200` patch proposal by ID | `404` unknown patch ID |
| `POST` | `/api/v1/patches/{patch_id}/verify` | `201` verification report (Phase 4) | `404` unknown patch ID |
| `GET` | `/api/v1/patches/{patch_id}/verification` | `200` latest verification report | `404` unknown patch / not verified yet |
| `GET` | `/api/v1/verifications/{verification_id}` | `200` verification report by ID | `404` unknown verification ID |
| `POST` | `/api/v1/incidents/{incident_id}/workflows` | `201` workflow (Phase 5) | `404` unknown ID, `409` active workflow exists |
| `GET` | `/api/v1/incidents/{incident_id}/workflows` | `200` workflows for incident | `404` unknown ID |
| `GET` | `/api/v1/workflows` | `200` workflows (`incident_id`/`status` filters) | `422` invalid status filter |
| `GET` | `/api/v1/workflows/{workflow_id}` | `200` workflow + executions + decision | `404` unknown workflow ID |
| `GET` | `/api/v1/workflows/{workflow_id}/history` | `200` transitions + executions | `404` unknown workflow ID |
| `GET` | `/api/v1/workflows/{workflow_id}/report` | `200` final incident response report | `404` unknown workflow ID |
| `POST` | `/api/v1/workflows/{workflow_id}/approve` | `200` approved workflow | `404` unknown ID, `409` not awaiting approval / verification not `passed` / duplicate decision, `422` blank reviewer or client-supplied state |
| `POST` | `/api/v1/workflows/{workflow_id}/reject` | `200` rejected workflow | `404` unknown ID, `409` invalid state / duplicate decision |
| `POST` | `/api/v1/workflows/{workflow_id}/cancel` | `200` cancelled workflow | `404` unknown ID, `409` already terminal |
| `POST` | `/api/v1/workflows/{workflow_id}/retry` | `200` resumed workflow | `404` unknown ID, `409` not failed / retry limit reached |
| `GET` | `/api/v1/incidents?search=&severity=&status=&error_type=` | `200` filtered incidents (Phase 6; unfiltered unchanged) | — |
| `GET` | `/api/v1/monitoring/status` | `200` monitoring status + sources (Phase 6) | — |
| `GET` | `/api/v1/monitoring/sources` | `200` configured sources only (Phase 6) | — |
| `GET` | `/api/v1/monitoring/events?limit=` | `200` persisted monitoring events (Phase 6) | `422` limit out of range |
| `POST` | `/api/v1/monitoring/start` · `/stop` · `/poll` | `200` status / poll result (Phase 6, idempotent, no path input) | — |
| `WS` | `/api/v1/ws/events` | live events + `ping`→`pong` (Phase 6) | — |
| `GET` | `/api/v1/dashboard/overview` | `200` real overview metrics (Phase 6) | — |
| `GET` | `/api/v1/dashboard/analytics` | `200` trends/distributions (Phase 6) | — |

> **Verified (live server, port 9000):** `POST .../diagnose` returns **201 Created** and `GET .../diagnosis` returns **200 OK** with the persisted diagnosis (root cause, category, confidence, evidence). Full suite: **88 pytest tests passed** (Phase 3 endpoints covered by automated tests; live verification follows the same restart pattern as Phase 2). Details: [Phase 2 completion report](../docs/phase2-completion-report.md), [Phase 3 completion report](../docs/phase3-completion-report.md).

### Incident object

```json
{
  "id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "filename": "error.log",
  "error_type": "NameError",
  "error_message": "name 'undefined_var' is not defined",
  "traceback": "Traceback (most recent call last):\n  File \"app.py\", line 10, in <module>\n...",
  "status": "detected",
  "severity": "medium",
  "created_at": "2026-01-01T12:00:00Z"
}
```

- `id` — UUID v4, generated per upload
- `status` — always `detected` on creation in Phase 1
- `severity` — heuristic: `high` (ImportError/SyntaxError family), `medium` (common runtime errors), `low` (unknown/unparsed)
- `created_at` — UTC timestamp

### Diagnosis object (Phase 2)

`POST /{incident_id}/diagnose` runs the Diagnoser Agent and returns a persisted,
schema-validated diagnosis. It explains the error — it never generates code fixes.

```json
{
  "id": "9c5e4f17-3b49-4af4-b602-b628e8771ccf",
  "incident_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "error_type": "NameError",
  "category": "undefined_name",
  "root_cause": "The name 'total_price' was referenced before any value was assigned to it.",
  "explanation": "Python raised NameError at app.py line 10: ...",
  "confidence": 0.87,
  "severity": "medium",
  "status": "completed",
  "primary_location": {"file": "app.py", "line": 10, "function": "<module>"},
  "evidence": [{"kind": "exception", "source": "error.log", "detail": "NameError: ..."}],
  "missing_context": [],
  "suggested_checks": ["Check whether 'total_price' is assigned before its first use at app.py line 10."],
  "provider": "offline",
  "created_at": "2026-01-01T12:00:00Z"
}
```

- `confidence` — deterministic evidence-based score in `[0, 1]` (entity extracted, traceback frames, retrieved source snippet each raise it; unknown errors stay ≤ 0.2).
- `status` — `completed`, or `insufficient_evidence` when no known pattern matches.
- `missing_context` — source/log files that could not be retrieved; diagnosis degrades to log-only instead of failing.
- Diagnosing transitions the incident `status` from `detected` to `diagnosed`. Re-diagnosing keeps history; `GET .../diagnosis` returns the latest.

Diagnoser settings: `SENTINELOPS_DIAGNOSER_PROVIDER` (default `offline`; future LLM providers plug in behind the same interface), `SENTINELOPS_SOURCE_ROOT` (where traceback-referenced source files are searched; default repository root), `SENTINELOPS_DIAGNOSIS_CONTEXT_LINES`.

### Patch proposal object (Phase 3)

`POST /{incident_id}/patches` runs the Fixer Agent over the latest diagnosis and returns a persisted proposal. A proposal is **not** an applied or verified fix.

```json
{
  "id": "5bc8a8a8-7e9f-4b71-b38f-8213113bf5f9",
  "incident_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "diagnosis_id": "9c5e4f17-3b49-4af4-b602-b628e8771ccf",
  "affected_file": "broken.py",
  "affected_line": 2,
  "problem_description": "SyntaxError at broken.py line 2: ...",
  "root_cause_explanation": "The Python parser could not parse the source: invalid syntax ...",
  "proposed_diff": "--- a/broken.py\n+++ b/broken.py\n@@ ...\n-if x\n+if x:\n",
  "diff_available": true,
  "suggested_fix": "Suggested fix (human review required): add the missing ':' ...",
  "change_explanation": "The retrieved failing line is a compound-statement header without its terminating colon ...",
  "suggested_tests": ["Import or run the module ... and confirm it parses without SyntaxError."],
  "status": "pending_review",
  "application_status": "not_applied",
  "verification_status": "not_verified",
  "provider": "offline",
  "created_at": "2026-01-01T12:00:00Z"
}
```

- `proposed_diff` is present only when the failing line was retrieved and a mechanical fix is reliable (currently: missing colon). Otherwise `diff_available` is `false`, `proposed_diff` is `null`, and `suggested_fix` describes the change in words — no file paths or code are invented.
- `status` is always `pending_review` in Phase 3. Human approval, patch application, and verification are **not implemented** (later phases).
- Generating a proposal never modifies source files, the incident, or its diagnosis.

Fixer setting: `SENTINELOPS_FIXER_PROVIDER` (default `offline`). Source inspection reuses `SENTINELOPS_SOURCE_ROOT` and stays confined to that root.

### Verification report object (Phase 4)

`POST /api/v1/patches/{patch_id}/verify` verifies the proposal in a disposable workspace and returns a persisted report. A `passed` report means the patch applied to the workspace copy and all required allowlisted checks passed there — production files are never changed.

```json
{
  "id": "…", "patch_id": "…", "incident_id": "…",
  "status": "passed", "stage": "complete",
  "isolation_backend": "workspace", "isolation_level": "workspace_only",
  "patch_applied": true,
  "summary": "Patch applied cleanly in the isolated workspace and all required checks passed there. …",
  "error": null, "notes": ["Copied 2 project test file(s) into the workspace."],
  "commands": [{"name": "syntax_check", "argv": ["…python", "-m", "py_compile", "broken.py"], "exit_code": 0, "timed_out": false, "duration_ms": 120, "stdout": "", "stderr": ""}],
  "duration_ms": 1500, "created_at": "2026-01-01T12:00:00Z"
}
```

- Statuses: `pending`/`running` (transient), `passed`, `failed` (bad diff, apply failure, failing/timed-out checks), `inconclusive` (no diff, target missing, or safe isolation unavailable — nothing executed).
- Commands come from a fixed server-side allowlist only (`py_compile`, project `pytest`); API requests and patch content cannot inject commands. Environment is sanitised (no secrets/API keys), per-command timeout applies, output is truncated.
- Isolation: `SENTINELOPS_VERIFIER_BACKEND=auto|container|workspace`. `auto` prefers Docker/Podman (none on this dev machine → fails closed `inconclusive`). The `workspace` backend (temp copy + subprocess) is **not an OS sandbox** and runs only with `SENTINELOPS_ALLOW_WORKSPACE_ISOLATION=true`.

Example:

```powershell
curl.exe -X POST "http://127.0.0.1:9000/api/v1/patches/<patch_id>/verify"
curl.exe "http://127.0.0.1:9000/api/v1/patches/<patch_id>/verification"
curl.exe "http://127.0.0.1:9000/api/v1/verifications/<verification_id>"
```

### Workflow object (Phase 5)

`POST /api/v1/incidents/{incident_id}/workflows` runs the Supervisor synchronously: Diagnoser → Fixer → Verifier (each step persisted by the existing Phase 2–4 conventions), then stops for a human. With default settings on this machine the verifier fails closed, so a typical first run ends `verification_failed` with an `inconclusive` verification — approval is then blocked (`409`) until a retry with a real isolation backend passes.

```json
{
  "id": "…", "incident_id": "…", "diagnosis_id": "…", "patch_id": "…",
  "verification_id": "…", "status": "awaiting_approval", "stage": "approval",
  "error": null, "retry_count": 0,
  "started_at": "2026-01-01T12:00:00Z", "completed_at": null,
  "approval": null,
  "executions": [{"agent_name": "diagnoser", "status": "succeeded", "attempt": 1}]
}
```

- States: `pending → diagnosing → diagnosed → generating_patch → patch_generated → verifying → verified → awaiting_approval → approved|rejected`, plus `verification_failed`, `failed`, `cancelled`. `verified` is reached **only** when the linked Phase 4 report is `passed`; `failed`/`inconclusive` verifications end at `verification_failed`.
- One active workflow per incident (`409` on duplicates); one human decision per workflow (unique in the database, `409` on duplicate/conflicting decisions). Approval is linked to the exact `patch_id` + `verification_id` and re-checks that the report is `passed` and belongs to that patch.
- Approval/rejection **only records the decision** (reviewer, comment, timestamp). It never applies the patch, edits sources, or deploys; the patch stays `pending_review`/`not_applied`.
- `retry` resumes a `failed`/`verification_failed` workflow from preserved results (existing diagnosis/patch are reused and recorded as `skipped` executions; the verifier re-runs and creates a new report). Cap: `SENTINELOPS_SUPERVISOR_MAX_RETRIES` (default 3). `GET .../report` assembles the final incident response report with `production_patch_applied: false, deployed: false`.

Example:

```powershell
curl.exe -X POST "http://127.0.0.1:9000/api/v1/incidents/<incident_id>/workflows"
curl.exe "http://127.0.0.1:9000/api/v1/workflows/<workflow_id>/history"
curl.exe -X POST "http://127.0.0.1:9000/api/v1/workflows/<workflow_id>/approve" -H "Content-Type: application/json" -d '{"reviewer":"alice","comment":"verified in isolation"}'
curl.exe "http://127.0.0.1:9000/api/v1/workflows/<workflow_id>/report"
```

Example (PowerShell / curl):

```powershell
curl.exe -X POST "http://127.0.0.1:9000/api/v1/incidents/<incident_id>/patches"
curl.exe "http://127.0.0.1:9000/api/v1/incidents/<incident_id>/patch"
curl.exe "http://127.0.0.1:9000/api/v1/patches/<patch_id>"
```

### Phase 6 — live monitoring, WebSocket events, dashboard APIs

Monitoring is **off by default** and only ever opens explicitly configured files:

```ini
SENTINELOPS_MONITOR_ENABLED=false
SENTINELOPS_MONITOR_LOG_PATHS=C:\path\to\app.log,C:\path\to\worker.log
SENTINELOPS_MONITOR_ALLOWED_DIRS=C:\path\to
SENTINELOPS_MONITOR_POLL_INTERVAL_SECONDS=1.0
SENTINELOPS_MONITOR_MAX_BYTES_PER_POLL=262144
SENTINELOPS_MONITOR_MAX_LINES_PER_POLL=1000
SENTINELOPS_MONITOR_MAX_SOURCES=20
```

Each configured path must resolve (symlinks included) inside an allowed directory (default: repository root + `backend/`); traversal and symlink escapes are rejected at load. A single asyncio poller tracks per-file offset + file identity, handles rotation/truncation/missing files, reads at most the configured bytes/lines per poll, reuses the Phase 1 parser, and creates incidents exactly like an upload (generated stored file, `detected`). Duplicates are prevented by a unique persisted fingerprint (source + file identity + offset + content hash) in the new `monitoring_events` table, which also records `file_missing`/`read_error`/`rotation_detected`/`truncation_detected`/`duplicate_skipped`. No API accepts a path, log content is never executed, monitored files are never modified, and secrets are redacted before storage/broadcast. Monitoring creates incidents only — start the Supervisor workflow from the dashboard/API as before; approval still never applies or deploys.

WebSocket events (`WS /api/v1/ws/events`): `connection.established` (with recent events), `incident.created`, `incident.status_changed`, `diagnosis.completed`, `patch.proposed`, `verification.completed`, `workflow.progress`, `workflow.approved`, `workflow.rejected`, `monitoring.event_detected`, `monitoring.duplicate_skipped`, `monitoring.status_changed`, `monitoring.error`, `monitoring.rotation_detected`, `monitoring.truncation_detected`. Send `ping`, receive `pong`; the server also pings idle clients. Payloads contain ids/statuses and redacted summaries only. Phase 1–5 has no auth layer, so the socket follows the same posture (localhost CORS origins) — add auth before exposing beyond localhost.

Dashboard APIs compute everything live from the Phase 1–5 tables: `GET /api/v1/dashboard/overview` (totals, open, high-severity, verified fixes, pending approvals, recent activity) and `GET /api/v1/dashboard/analytics` (14-day trend, severity/status/category distributions, verification and approval stats). New tests: `tests/test_monitoring.py`, `tests/test_websocket.py`, `tests/test_dashboard.py`. Full suite: **174 passed, 1 skipped**.

## Example: upload a log via Swagger UI

1. Start the server (above) and open http://127.0.0.1:8000/docs.
2. Expand **POST /api/v1/incidents/upload** → **Try it out**.
3. Click the file picker and choose a `.log` or `.txt` file containing e.g.:

   ```
   Traceback (most recent call last):
     File "app.py", line 10, in <module>
       print(undefined_var)
   NameError: name 'undefined_var' is not defined
   ```

4. Click **Execute**. The `201` response contains the incident `id`.
5. Copy the `id`, expand **GET /api/v1/incidents/{incident_id}**, paste it, and **Execute** to retrieve the stored incident. **GET /api/v1/incidents** lists all incidents.

### Example: upload with PowerShell / curl

```powershell
curl.exe -X POST "http://127.0.0.1:8000/api/v1/incidents/upload" -F "file=@error.log"
curl.exe "http://127.0.0.1:8000/api/v1/incidents"
curl.exe "http://127.0.0.1:8000/health"
```

## Running tests

```powershell
cd backend
.venv\Scripts\Activate.ps1
pytest -v
```

The suite covers: homepage, health, successful upload (`.log` and `.txt`), invalid extension, empty/whitespace file, oversized upload (413) and the exact 2 MB boundary, incident retrieval (+404), incident listing, filename sanitisation, parser exception detection (parametrised), traceback extraction, multiple-error handling, and logs without Python exceptions. Phase 2 adds diagnoser rule/category tests, confidence bounds and schema validation, source retrieval (found/missing), missing-log fallback, diagnose endpoint persistence, status transition, and 404 handling.

Tests use FastAPI's `TestClient` against the real app and SQLite database. Uploaded test files land in `uploads/` and rows in `sentinelops.db` — both are git-ignored and safe to delete between runs.

## Upload security

- Only `.log` / `.txt` extensions are accepted (case-insensitive).
- Bodies over **2 MB** are rejected with `413`; empty or whitespace-only files with `400`.
- Filenames are sanitised (directory traversal stripped, unsafe characters replaced) and stored on disk under a generated `uuid4 hex + extension` name inside `uploads/`.
- Uploaded content is decoded as text with replacement of invalid bytes and is **never executed, imported, or evaluated**.
- Environment secrets are never exposed in responses; configuration comes from `.env`/environment only.

## Log parser

`app/services/log_parser.py` provides `parse_log_content(text) -> ParsedLog(error_type, error_message, traceback, severity)`:

- Recognises common Python exceptions — `NameError`, `TypeError`, `ValueError`, `ImportError`/`ModuleNotFoundError`, `AttributeError`, `KeyError`, and more, including custom `*Error` names.
- With multiple errors, the **last** exception wins (the one that propagated in a traceback).
- Extracts the last `Traceback (most recent call last):` block when present.
- Logs with no identifiable exception return `UnknownError` / severity `low` with the first meaningful line as the message.

This is deterministic heuristic parsing — **not** AI root-cause analysis.

## Project structure (backend)

```
app/
  main.py            # FastAPI app, CORS, router wiring, lifespan init
  config.py          # pydantic-settings (SENTINELOPS_* env vars)
  database.py        # SQLAlchemy engine/session, init_db, get_db
  models/incident.py # Incident ORM model (UUID, UTC timestamps)
  models/diagnosis.py# Diagnosis ORM model (Phase 2)
  schemas/incident.py# IncidentResponse, HealthResponse, ...
  schemas/diagnosis.py# DiagnosisResult/Response, EvidenceItem (Phase 2)
  agents/
    diagnoser.py     # Diagnoser Agent orchestrator (Phase 2)
    providers.py     # provider interface + offline rule-based provider
    rules.py         # deterministic root-cause rules
    fixer.py         # Fixer Agent (Phase 3)
    verifier.py      # Verifier Agent (Phase 4)
    supervisor.py    # Supervisor Agent orchestration + approval gate (Phase 5)
  routes/
    health.py        # GET /health
    incidents.py     # POST upload, GET list, GET by id
    diagnoses.py     # POST diagnose, GET latest diagnosis (Phase 2)
    patches.py       # patch proposals (Phase 3)
    verifications.py # isolated verification (Phase 4)
    workflows.py     # Supervisor workflows + human decisions (Phase 5)
  services/
    log_parser.py    # heuristic Python exception parser
    context_retriever.py # log + source retrieval for diagnosis (Phase 2)
tests/
  test_health.py  test_incidents.py  test_log_parser.py
  test_diagnoser.py  test_diagnosis_api.py   # Phase 2
uploads/             # stored raw logs (.gitkeep keeps the folder)
```
