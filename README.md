# SentinelOps — Multi-Agent Incident Response Copilot

SentinelOps is an autonomous multi-agent system that detects software errors, investigates root causes, generates code patches, verifies fixes in a sandbox, and requests human approval before deployment.

> **Current status:** Phases 1–4 are complete. The backend accepts Python error logs, stores incidents in SQLite, diagnoses root causes (Phase 2), generates human-reviewable patch proposals (Phase 3), and verifies proposals inside an isolated workspace without touching original files (Phase 4). Human approval and production patch application/deployment are later phases (not started).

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

## API (Phase 1 + Phase 2 + Phase 3 + Phase 4)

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
| `POST` | `/api/v1/incidents/{incident_id}/patches` | Phase 3: generate a patch proposal (`pending_review`), returns `201`; `409` if not diagnosed yet |
| `GET` | `/api/v1/incidents/{incident_id}/patch` | Phase 3: latest patch proposal for the incident |
| `GET` | `/api/v1/patches/{patch_id}` | Phase 3: retrieve one patch proposal by patch ID |
| `POST` | `/api/v1/patches/{patch_id}/verify` | Phase 4: verify the proposal in an isolated workspace, returns `201` report (`passed`/`failed`/`inconclusive`) |
| `GET` | `/api/v1/patches/{patch_id}/verification` | Phase 4: latest verification report for the patch |
| `GET` | `/api/v1/verifications/{verification_id}` | Phase 4: retrieve one verification report by ID |

Full backend details: [backend README](backend/README.md).

### Verified results

Live-verified against the running server (FastAPI on port 9000):

| Check | Result |
|---|---|
| `POST /api/v1/incidents/{incident_id}/diagnose` | **201 Created** — diagnosis persisted |
| `GET /api/v1/incidents/{incident_id}/diagnosis` | **200 OK** — latest diagnosis returned (root cause, category, confidence, evidence) |

Phase 3 endpoints are covered by the automated suite below (live-server verification follows the same restart pattern as Phase 2).

Automated tests: **116 passed** (88 Phase 1–3 + 28 Phase 4). See the [Phase 2](docs/phase2-completion-report.md), [Phase 3](docs/phase3-completion-report.md), and [Phase 4](docs/phase4-completion-report.md) completion reports.

## Safety stance

Uploaded logs are **data, never code**: they are never executed, imported, or evaluated. Filenames are sanitised, uploads are size/extension/emptiness-checked, and files are stored under generated unique names. Phase 1 log parsing is deterministic heuristic pattern matching. The Phase 2 Diagnoser's default provider is a deterministic offline rule-based engine behind a pluggable interface (no LLM is configured or called yet); it returns explanations with evidence and confidence. The Phase 3 Fixer only *proposes* patches for human review: it never edits source files, never applies or executes patches, confines source inspection to the configured source root, and returns a labelled suggestion without a diff when a reliable fix cannot be derived. Keep the four stages distinct: **proposal ≠ approval ≠ application ≠ verification** — only the first exists today.

## Roadmap

- **Phase 1** — Backend foundation + manual log upload ✅ complete, verified
- **Phase 2** — Diagnoser Agent (root-cause diagnosis) ✅ complete, live-verified (diagnose → 201, diagnosis → 200)
- **Phase 3** — Fixer Agent (patch proposals, `pending_review`) ✅ complete — proposals only, never applied
- **Phase 4** — Verifier Agent (isolated workspace verification) ✅ complete — originals never modified; no container runtime on the dev machine, so the default fails closed as `inconclusive` unless a container backend is available or workspace isolation is explicitly enabled (see report)
- Phase 5/6 — Human approval workflow, production application, deployment, React frontend *(not started)*
