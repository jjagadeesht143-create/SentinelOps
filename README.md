# SentinelOps — Multi-Agent Incident Response Copilot

SentinelOps is an autonomous multi-agent system that detects software errors, investigates root causes, generates code patches, verifies fixes in a sandbox, and requests human approval before deployment.

> **Current status:** Phase 1 (backend foundation + log upload) and Phase 2 (Diagnoser Agent) are complete and verified. The backend accepts Python error logs, stores incidents in SQLite, and — on demand — diagnoses root causes with evidence and a confidence score. No automatic code fixing yet (Phase 3, not started).

## Architecture overview

```
┌────────────────┐   upload .log/.txt    ┌──────────────────────────────┐
│  Swagger UI /  │ ────────────────────▶ │  FastAPI backend (Phase 1)    │
│  future React  │ ◀──────────────────── │  /api/v1/incidents            │
└────────────────┘   incident/diagnosis  │   ├─ heuristic log parser     │
                     JSON                │   ├─ Diagnoser Agent (Ph. 2)  │
                                          │   ├─ SQLite (incidents)       │
                                          │   └─ uploads/ (raw logs)      │
                                          └──────────────────────────────┘
         Future phases: multi-agent investigation → patch generation →
         sandbox verification → human approval → deployment (not in Phase 1)
```

See [architecture docs](docs/architecture.md) for the full breakdown.

## Quick start (Windows / PowerShell)

```powershell
cd SentinelOps\backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn app.main:app --reload --port 8000
```

Then open:

- Swagger UI: http://127.0.0.1:8000/docs
- Health check: http://127.0.0.1:8000/health

Run tests:

```powershell
cd SentinelOps\backend
.venv\Scripts\Activate.ps1
pytest -v
```

## Repository layout

```
SentinelOps/
├─ backend/          # FastAPI app, tests, SQLite DB, uploaded logs
│  ├─ app/           # main, config, database, models, schemas, routes, services
│  ├─ tests/         # pytest suite (TestClient + log parser)
│  └─ uploads/       # stored raw log files (git-ignored except .gitkeep)
├─ frontend/         # placeholder for the future React UI
└─ docs/             # architecture documentation
```

## API (Phase 1 + Phase 2)

| Method | Path | Description |
|---|---|---|
| `GET` | `/` | Service index / welcome |
| `GET` | `/health` | Health check |
| `GET` | `/docs` | Swagger UI (interactive API docs) |
| `GET` | `/api/v1/incidents` | List incidents, newest first |
| `GET` | `/api/v1/incidents/{incident_id}` | Retrieve one incident |
| `POST` | `/api/v1/incidents/upload` | Upload a `.log`/`.txt` file (max 2 MB), returns `201` with the incident including its unique `id` |
| `POST` | `/api/v1/incidents/{incident_id}/diagnose` | Phase 2: diagnose root cause (confidence + evidence), persists diagnosis, returns `201` |
| `GET` | `/api/v1/incidents/{incident_id}/diagnosis` | Phase 2: latest persisted diagnosis |

Full backend details: [backend README](backend/README.md).

### Verified results

Live-verified against the running server (FastAPI on port 9000):

| Check | Result |
|---|---|
| `POST /api/v1/incidents/{incident_id}/diagnose` | **201 Created** — diagnosis persisted |
| `GET /api/v1/incidents/{incident_id}/diagnosis` | **200 OK** — latest diagnosis returned (root cause, category, confidence, evidence) |

Automated tests: **67 passed** (31 Phase 1 + 36 Phase 2). See [Phase 2 completion report](docs/phase2-completion-report.md).

## Safety stance

Uploaded logs are **data, never code**: they are never executed, imported, or evaluated. Filenames are sanitised, uploads are size/extension/emptiness-checked, and files are stored under generated unique names. Phase 1 log parsing is deterministic heuristic pattern matching. The Phase 2 Diagnoser's default provider is a deterministic offline rule-based engine behind a pluggable interface (no LLM is configured or called yet); it returns explanations with evidence and confidence, and never generates or applies code fixes.

## Roadmap

- **Phase 1** — Backend foundation + manual log upload ✅ complete, verified
- **Phase 2** — Diagnoser Agent (root-cause diagnosis) ✅ complete, live-verified (diagnose → 201, diagnosis → 200)
- Phase 3 — Patch generation + sandbox verification of generated patches *(not started)*
- Phase 4 — Human approval workflow and React frontend
