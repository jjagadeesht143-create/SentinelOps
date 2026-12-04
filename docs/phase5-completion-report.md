# SentinelOps — Phase 5 Completion Report (Supervisor Agent)

**Date:** 2026-12-04
**Scope:** Supervisor orchestration of the existing Diagnoser → Fixer → Verifier agents, persisted workflows, and a mandatory human approval gate. No production patch application, no deployment (Phase 6, not started). Changes are uncommitted pending owner review.

## Distinctions (kept explicit everywhere)

| Stage | Status |
|---|---|
| Patch proposal (Phase 3) | exists (`pending_review`) |
| Verification in isolated environment (Phase 4) | exists (`passed`/`failed`/`inconclusive`) |
| Workflow verification state (Phase 5) | `verified` **only** when the linked Phase 4 report is `passed` |
| Human approval | ✅ implemented as a recorded decision (`approved`/`rejected`, reviewer, timestamp) |
| Production patch application | ❌ never performed (approval does not apply anything) |
| Deployment | ❌ never performed |

## Orchestration design (no duplicated agent logic)

`SupervisorAgent` (`backend/app/agents/supervisor.py`) calls `DiagnoserAgent.diagnose()`, `FixerAgent.propose()`, and `VerifierAgent.verify()` directly and persists each result with the exact Phase 2–4 row conventions (diagnoses, patch_proposals, verifications tables reused; incident `detected → diagnosed` preserved). Execution is synchronous per request, and each agent step commits before the next starts, so any failure preserves all previous agent results. Injecting stub agents in tests proves diagnoser/fixer failures are handled without touching the real agents' logic. Patches are executed only inside the Phase 4 Verifier; the Supervisor never runs patch content itself.

Workflow: `POST /api/v1/incidents/{id}/workflows` (201) → `pending → diagnosing → diagnosed → generating_patch → patch_generated → verifying` → on `passed`: `verified → awaiting_approval`; on `failed`/`inconclusive`: `verification_failed`; on agent exception: `failed`. `GET /api/v1/workflows/{id}/report` assembles the final incident response report from the persisted incident/diagnosis/patch/verification/approval records, always with `production_patch_applied: false, deployed: false`.

## API

| Endpoint | Behavior |
|---|---|
| `POST /api/v1/incidents/{incident_id}/workflows` | 201 workflow detail; 404 unknown incident; 409 an active workflow already exists for the incident |
| `GET /api/v1/incidents/{incident_id}/workflows` | 200 list for incident; 404 unknown incident |
| `GET /api/v1/workflows?incident_id=&status=` | 200 list, newest first; 422 invalid status value |
| `GET /api/v1/workflows/{workflow_id}` | 200 detail + executions + approval; 404 unknown ID |
| `GET /api/v1/workflows/{workflow_id}/history` | 200 persisted transitions + executions; 404 unknown ID |
| `GET /api/v1/workflows/{workflow_id}/report` | 200 final report; 404 unknown ID |
| `POST /api/v1/workflows/{workflow_id}/approve` | 200 approved; 409 not `awaiting_approval`, verification not `passed`, or duplicate/conflicting decision; 422 blank reviewer / client-supplied state fields |
| `POST /api/v1/workflows/{workflow_id}/reject` | 200 rejected; same 409/422 guards |
| `POST /api/v1/workflows/{workflow_id}/cancel` | 200 cancelled; 409 already terminal |
| `POST /api/v1/workflows/{workflow_id}/retry` | 200 resumed workflow; 409 not `failed`/`verification_failed` or retry limit reached |

Examples:

```powershell
curl.exe -X POST "http://127.0.0.1:9000/api/v1/incidents/<incident_id>/workflows"
curl.exe "http://127.0.0.1:9000/api/v1/workflows/<workflow_id>"
curl.exe "http://127.0.0.1:9000/api/v1/workflows/<workflow_id>/history"
curl.exe -X POST "http://127.0.0.1:9000/api/v1/workflows/<workflow_id>/approve" -H "Content-Type: application/json" -d '{"reviewer":"alice","comment":"verified in isolation"}'
curl.exe -X POST "http://127.0.0.1:9000/api/v1/workflows/<workflow_id>/reject" -H "Content-Type: application/json" -d '{"reviewer":"bob","comment":"not now"}'
curl.exe -X POST "http://127.0.0.1:9000/api/v1/workflows/<workflow_id>/cancel"
curl.exe -X POST "http://127.0.0.1:9000/api/v1/workflows/<workflow_id>/retry"
curl.exe "http://127.0.0.1:9000/api/v1/workflows/<workflow_id>/report"
```

## Database changes

Four new tables (no existing table changed; `init_db` registers the new module only):

- `workflows`: id, incident FK, nullable diagnosis/patch/verification FKs (exact linked records), status, stage, error, retry_count, started_at, completed_at, created_at, updated_at.
- `workflow_executions`: workflow FK, agent_name, stage, status (`running`/`succeeded`/`failed`/`inconclusive`/`skipped`), attempt number, result_id, error, started/completed timestamps, duration_ms.
- `workflow_transitions`: workflow FK, from_status (null on creation), to_status, stage, actor (`supervisor` or `human:<reviewer>`), detail, created_at — append-only history.
- `workflow_approvals`: workflow FK with a **unique constraint** (one decision per workflow), patch FK, verification FK, decision, reviewer, comment, created_at.

New setting: `SENTINELOPS_SUPERVISOR_MAX_RETRIES` (default 3). `SENTINELOPS_ALLOW_WORKSPACE_ISOLATION=false` and every Phase 4 security default are unchanged.

## Approval and rejection behavior

Approval/rejection is possible only from `awaiting_approval`. The Supervisor re-reads the linked verification row and requires: it exists, its `patch_id` equals the workflow's `patch_id`, the patch belongs to the workflow's incident, and its status is exactly `passed`. Failed or inconclusive reports therefore cannot be approved even if a workflow row were corrupted into `awaiting_approval` (covered by unit tests that seed exactly that state). The decision, reviewer, and timestamp are persisted; a second decision — approve-after-approve, reject-after-approve, approve-after-reject — returns 409, and the unique constraint makes a double record impossible at the database level. Recording a decision never mutates the patch proposal (still `pending_review`/`not_applied`), never touches source files, and never deploys.

## Failure and retry handling

- Missing incident/workflow → 404 with no workflow created.
- Diagnoser exception → workflow `failed` at stage `diagnosis`, execution recorded `failed` with the exception text; fixer exception → `failed` at `patch_generation` with the diagnosis preserved and readable.
- Verifier `failed` (bad diff/apply/check failure) and `inconclusive` (no diff, missing target, isolation unavailable) both → `verification_failed`, with the verification execution recorded `failed`/`inconclusive` respectively; the report row is preserved.
- Duplicate active workflow for one incident → 409 naming the active workflow; a terminal workflow (approved/rejected/failed/verification_failed/cancelled) no longer blocks a new start.
- `retry` is allowed only from `failed`/`verification_failed`, increments `retry_count`, clears the error/completion time, and resumes: preserved diagnosis/patch rows are reused (recorded as `skipped` executions) and the verifier creates a **new** report — the previous report remains retrievable by ID. Cap enforced server-side (default 3).
- `cancel` is allowed from any non-terminal state and refused (409) once terminal.
- All transitions pass through the server-side `ALLOWED_TRANSITIONS` table; illegal moves raise before any write.

## Security controls

- Phase 4 isolation is never bypassed: the Supervisor delegates execution solely to `VerifierAgent` with the existing backend selection and `SENTINELOPS_ALLOW_WORKSPACE_ISOLATION=false` default (verified unchanged in `backend/.env.example` and `backend/app/config.py`).
- No automatic source modification, patch application, or deployment exists anywhere in the new code; tests hash the original source before/after a full run and assert the patch stays `pending_review` after approval.
- Client-supplied workflow states are impossible: decision requests accept only `reviewer` (non-blank) and `comment`; extra fields → 422. The `status` list filter is validated against the server-side vocabulary (422 otherwise).
- Duplicate/conflicting decisions are blocked twice: state check + existence check in the Supervisor, and a unique constraint in SQLite.

## Test results

Command: `backend/.venv/Scripts/python.exe -m pytest -q` from `backend/` (unsandboxed shell; the sandboxed shell cannot create TestClient sockets — the Phase 1 report documents the same `WinError 10013` environment limit).

**150 passed, 0 failed** = 116 Phase 1–4 (unchanged) + 34 new Phase 5 tests (17 unit in `test_supervisor.py`, 17 API in `test_workflows_api.py`), covering: successful end-to-end orchestration with hash-proven untouched originals, final report linkage, human approval (decision linked to exact patch + verification, patch still unapplied), human rejection, duplicate approval and conflicting decisions, client-supplied state rejection (422), diagnoser failure, fixer failure with preserved diagnosis, verifier failure (failing project tests) with approval blocked, inconclusive verification (default fail-closed posture, zero commands) with approval blocked, missing incident/workflow 404s, duplicate workflow 409, invalid transitions (retry/cancel/approve from wrong states), workflow persistence + exact transition history + list filters, cancellation guards and re-start after cancel, and retry resuming from preserved results with the old verification report intact. One fixture defect was caught during development (a one-line source makes the Fixer correctly produce a suggestion-only proposal, hence `inconclusive`, not `failed`); the test was fixed to fail at the verifier checks stage instead — no product code changed for it.

## Limitations

- Orchestration is synchronous: a slow project test suite inside verification blocks the start/retry request for its duration (bounded by the Phase 4 per-command timeout). No background queue exists.
- Concurrency protection is an application-level active-workflow check plus the approvals unique constraint; SQLite serializes writers in practice for this local deployment, but there is no cross-process lock.
- With no container runtime on this machine and the workspace opt-in off (the secure default), real workflows end `verification_failed`/`inconclusive` until an operator enables a backend — by design; tests enable workspace isolation only against throwaway fixture projects.
- Retry reuses the preserved diagnosis/patch; re-diagnosis or a fresh patch requires starting a new workflow after the old one reaches a terminal state.
- Live verification on port 9000 follows the earlier pattern: restart the server to pick up new routes; automated `TestClient` verification is complete.

## Files

New: `app/agents/supervisor.py`, `app/models/workflow.py`, `app/schemas/workflow.py`, `app/routes/workflows.py`, `tests/test_supervisor.py`, `tests/test_workflows_api.py`, this report.
Edited (additive only): `app/config.py` (retry cap), `app/database.py`, `app/main.py`, `app/models/__init__.py`, `app/schemas/__init__.py`, `app/agents/__init__.py`, `.env.example`, `README.md`, `backend/README.md`, `docs/architecture.md`.

Phases 1–4 confirmed intact: all 116 prior tests pass unchanged in the same run, original source files remain unmodified (hashed in tests), and `SENTINELOPS_ALLOW_WORKSPACE_ISOLATION=false` is preserved. Stopped after Phase 5; nothing committed or pushed pending owner review.
