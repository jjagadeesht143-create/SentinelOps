# SentinelOps — Phase 6 Completion Report (Live Monitoring and Dashboard)

**Date:** 2026-12-05
**Scope:** Live application monitoring (6A), real-time backend updates (6B), React dashboard (6C), and integration with Phase 1–5 (6D). No production patch application, no deployment, no automatic workflow start. Changes are uncommitted pending owner review; nothing pushed.

## Frontend framework and architecture

The existing frontend was a placeholder README with no framework, `package.json`, or build tooling, so the planned React frontend was created in place (no competing frontend): React 18 + Vite 5, hash-routed single-page app in [frontend/src/App.jsx](../frontend/src/App.jsx) with [api.js](../frontend/src/api.js) (REST + WebSocket URL) and [styles.css](../frontend/src/styles.css). Vite proxies `/api` (including WebSocket upgrade) and `/health` to the backend on port 8000. Pages: Overview, Live Monitoring, Incidents, AI Agent Workflow, Patch Review, Analytics — all fed by real APIs with explicit empty states; no hardcoded metrics.

## Live monitoring implementation (6A)

- [log_monitor.py](../backend/app/services/log_monitor.py): single shared `LogMonitor`, one asyncio polling task for all sources (no per-file threads, start/stop idempotent). Sources come only from `SENTINELOPS_MONITOR_LOG_PATHS`; `validate_monitor_path` resolves symlinks and requires containment in `SENTINELOPS_MONITOR_ALLOWED_DIRS` (default: repo root + `backend/`), rejecting traversal and symlink escapes. No monitoring API accepts a path.
- Detection reuses Phase 1 `parse_log_content` (supported patterns = parser exceptions/tracebacks; INFO-only appends create nothing). New bytes are read bounded by `MONITOR_MAX_BYTES_PER_POLL` (256 KB) and tail-kept `MONITOR_MAX_LINES_PER_POLL` (1000), with a partial-line buffer so split lines are not lost or re-read.
- Incidents are created with the upload persistence shape (generated stored file in `uploads/`, `filename` = source label, `status=detected`), so every Phase 2–5 flow works unchanged. Monitored files are opened read-only, hashed in tests to prove they are never modified, and log content is never executed.
- Rotation (file-identity `(st_dev, st_ino)` change), truncation (size < offset), missing files and read errors reset/record state without stopping other sources; a missing file that later appears is picked up.
- Deduplication: unique `dedup_fingerprint` = SHA-256(source + file identity + start offset + content hash) in the new `monitoring_events` table; re-polls and identical chunk replays record `duplicate_skipped` and create no second incident.
- Status: `GET /api/v1/monitoring/status|sources|events`, `POST /api/v1/monitoring/start|stop|poll`. Monitoring is disabled by default (`SENTINELOPS_MONITOR_ENABLED=false`); it creates incidents only — a human/dashboard action starts the Supervisor workflow.

## Real-time updates (6B)

- [event_bus.py](../backend/app/services/event_bus.py): one bounded `ConnectionManager` with a 100-event recent ring; [events route](../backend/app/routes/events.py) serves `WS /api/v1/ws/events` with a `connection.established` welcome (recent events), `ping`→`pong`, 30s idle server pings, dead-connection pruning and graceful disconnect cleanup.
- Events emitted after DB commit by the existing routes: `incident.created`, `incident.status_changed`, `diagnosis.completed`, `patch.proposed`, `verification.completed`, `workflow.progress`, `workflow.approved`, `workflow.rejected`, `monitoring.event_detected`, `monitoring.duplicate_skipped`, `monitoring.status_changed`, `monitoring.error`, `monitoring.rotation_detected`, `monitoring.truncation_detected`.
- Payloads contain ids, statuses and redacted summaries only (see Security). The dashboard client reconnects with exponential backoff (1s→15s) and shows connection state. Phase 1–5 has no auth layer, so the socket follows the same posture (localhost CORS origins) — documented limitation, not a weakened control.

## Dashboard pages and features (6C/6D)

- **Overview:** total/open/high-severity incidents, verified fixes (`passed` verifications), pending approvals (`awaiting_approval`), monitoring state, recent incidents, live event feed.
- **Live Monitoring:** status, configured sources with per-source counters, recent events, start/stop/poll-once controls, monitoring errors.
- **Incidents:** search + severity/status filters (new optional query params on `GET /api/v1/incidents`), detail with traceback and diagnosis, Run Diagnoser and Start Supervisor workflow actions.
- **AI Agent Workflow:** workflow list/detail with per-agent (Diagnoser/Fixer/Verifier/Supervisor) status, executions, persisted history, failed/inconclusive chips, retry/cancel.
- **Patch Review:** unified diff, fix explanation, verification result, approval/rejection with required reviewer; buttons enabled only from `awaiting_approval`; decisions display from the report (`production_patch_applied: false`, `deployed: false`).
- **Analytics:** 14-day incident trend, severity/status/category distributions, verification success/failure, workflow/approval stats — all computed live in [dashboard.py](../backend/app/routes/dashboard.py).

Intended workflow is preserved end to end: Live Log Monitoring → Incident Detection → Supervisor → Diagnoser → Fixer → Verifier → Human Approval → Incident Response Report.

## Database changes

One new table, no existing table altered: `monitoring_events` (id, source_id/label, event_type, nullable incident_id, unique nullable dedup_fingerprint, error_type, severity, redacted message/detail, created_at). Registered additively in `init_db` / models package.

## Security protections

- Only explicitly configured files inside allowed directories are ever opened; whole-computer scanning is impossible by construction; traversal/symlink escapes rejected (tested).
- `SENTINELOPS_ALLOW_WORKSPACE_ISOLATION=false` preserved in `.env` and `.env.example`; patches still execute only inside the Phase 4 Verifier; no shell execution was added; no auto-apply/deployment path exists.
- Secrets: [redaction.py](../backend/app/services/redaction.py) masks `password/token/api_key/secret/Bearer/JWT/GitHub/AWS`-style values; applied to incident fields created by monitoring, monitoring events, dashboard overview output, and every broadcast payload (tested with planted secrets).
- Bounded resources: one poller task, capped sources (20), bytes/lines per poll, event ring (100), events API limit (≤200). Human approval requirements unchanged (server-side Phase 5 guards untouched).

## Test and build results

- Backend (unsandboxed venv, sandboxed shell cannot open TestClient sockets — `WinError 10013`, same limit documented in Phase 1/5 reports): `.\.venv\Scripts\python.exe -m pytest -q` → **174 passed, 1 skipped in 38.28s**. The 150 Phase 1–5 tests pass unchanged in the same run; 24 new Phase 6 tests pass (monitoring: detection, INFO-only, dedup, rotation, truncation, missing file, unauthorized/traversal/symlink paths, unmodified monitored file, secret redaction, bounded large append, status/events/poll/start/stop APIs; WebSocket: welcome+recent, ping/pong, graceful disconnect, payload redaction; dashboard: real overview counts, analytics totals, redaction, incident filtering, workflow + approval display with originals hash-verified). 1 skipped = symlink-escape test when the host forbids symlink creation.
- Frontend: `npm install` (local `.npm-cache`, gitignored) then `npm run build` → success (Vite 5.4.21, 32 modules, `dist/index.html` 0.42 kB, JS 165.98 kB / gzip 51.33 kB). No frontend unit-test runner exists, so build is the frontend gate.
- Live smoke (real uvicorn on port 8766, started and stopped by this session): `GET /health` healthy; `GET /api/v1/dashboard/overview`, `/analytics`, `/api/v1/monitoring/status` all returned real data (578 stored test incidents). The dashboard UI was verified by production build + API integration tests, not by a browser session — no browser tooling was available in this environment.

## Known limitations

- Polling (default 1s) rather than OS file events; a partial final line is held until its newline arrives. Monitoring state (offsets) is in-memory — after a restart, files are re-read from offset 0, with the persisted fingerprint preventing duplicate incidents only for chunks already recorded at the same file identity/offset.
- Events are in-process only (single server instance); no persistence or cross-process fan-out. Synchronous Phase 5 orchestration limits from earlier phases still apply.
- No authentication exists anywhere in Phase 1–6 (consistent with Phase 1–5); do not expose the dashboard or WebSocket beyond localhost until auth is added.
- Severity vocabulary remains `high/medium/low` (no `critical`); Overview reports high-severity as the critical/high bucket. Identical errors legitimately appended at new offsets create new incidents by design — dedup targets the same log event, not recurring failures.

## Phase 1–5 confirmation

All 150 Phase 1–5 tests pass in the full run; Phase 1–5 routes, models, agents and security defaults are untouched except additive event broadcasts after commit and optional incident-list filters (defaults preserve prior behaviour). Original source files remain unmodified (hash assertions in workflow tests), approval still records a decision only, and `SENTINELOPS_ALLOW_WORKSPACE_ISOLATION=false` is intact.

## Files

New: `backend/app/models/monitoring.py`, `backend/app/schemas/monitoring.py`, `backend/app/services/log_monitor.py`, `backend/app/services/event_bus.py`, `backend/app/services/redaction.py`, `backend/app/routes/monitoring.py`, `backend/app/routes/dashboard.py`, `backend/app/routes/events.py`, `backend/tests/test_monitoring.py`, `backend/tests/test_websocket.py`, `backend/tests/test_dashboard.py`, `frontend/package.json`, `frontend/package-lock.json`, `frontend/vite.config.js`, `frontend/index.html`, `frontend/src/{main.jsx,App.jsx,api.js,styles.css}`, this report.
Edited (additive): `backend/app/config.py`, `database.py`, `main.py`, `models/__init__.py`, `schemas/__init__.py`, `routes/incidents.py`, `routes/diagnoses.py`, `routes/patches.py`, `routes/verifications.py`, `routes/workflows.py`, `backend/.env.example`, `README.md`, `backend/README.md`, `frontend/README.md`, `docs/architecture.md`, `.gitignore`.

Stopped after Phase 6. Nothing committed or pushed, pending owner review.
