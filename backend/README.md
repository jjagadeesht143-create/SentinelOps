# SentinelOps Backend (Phase 1 + Phase 2)

FastAPI backend with secure manual log upload, heuristic Python log parsing, SQLite incident storage, and the Phase 2 Diagnoser Agent (root-cause diagnosis with confidence and evidence; no automatic code fixing).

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

> **Verified (live server, port 9000):** `POST .../diagnose` returns **201 Created** and `GET .../diagnosis` returns **200 OK** with the persisted diagnosis (root cause, category, confidence, evidence). Full suite: **67 pytest tests passed**. Details: [Phase 2 completion report](../docs/phase2-completion-report.md).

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
  routes/
    health.py        # GET /health
    incidents.py     # POST upload, GET list, GET by id
    diagnoses.py     # POST diagnose, GET latest diagnosis (Phase 2)
  services/
    log_parser.py    # heuristic Python exception parser
    context_retriever.py # log + source retrieval for diagnosis (Phase 2)
tests/
  test_health.py  test_incidents.py  test_log_parser.py
  test_diagnoser.py  test_diagnosis_api.py   # Phase 2
uploads/             # stored raw logs (.gitkeep keeps the folder)
```
