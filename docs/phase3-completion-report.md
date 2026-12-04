# SentinelOps — Phase 3 Completion Report (Fixer Agent)

**Date:** 2026-12-04
**Scope:** Fixer Agent proposing minimal patch proposals from persisted Phase 2 diagnoses. Proposal generation only — no patch application, no sandbox execution, no verification (Phase 4, not started).

## Distinctions (kept explicit everywhere)

| Stage | Status |
|---|---|
| Generated patch proposal | ✅ implemented (`pending_review`) |
| Human approval | ❌ not implemented (later phase) |
| Actual patch application | ❌ never performed (`application_status: "not_applied"`) |
| Verification | ❌ not performed (`verification_status: "not_verified"`; only suggested steps are returned) |

## Design (reuses Phase 2 structures)

- Consumes the persisted `Diagnosis` (category, root_cause, explanation, affected_file/line) — the Phase 2 `DiagnosisResult`/`Diagnosis` structures are reused, not duplicated. Source context comes from the Phase 2 `ContextRetriever` (source-root-confined, read-only).
- `FixerAgent` mirrors `DiagnoserAgent`: retriever → provider (`propose(...)` protocol, offline default via `SENTINELOPS_FIXER_PROVIDER`) → Pydantic-validated `PatchProposalResult` (`extra="forbid"`, status literal `pending_review`).
- **Diff policy:** a unified diff is computed in memory (`difflib`) only when the failing source line was actually retrieved and the edit is mechanical — currently a missing colon on a compound-statement header (unbalanced parens/continuations refused). Every other category returns a clearly labelled `suggested_fix` with `proposed_diff: null`. No file paths, values, or code are invented.

## API

| Endpoint | Behavior |
|---|---|
| `POST /api/v1/incidents/{incident_id}/patches` | 201 proposal; 404 unknown incident; 409 no diagnosis yet (says to diagnose first); 503 bad provider config |
| `GET /api/v1/incidents/{incident_id}/patch` | 200 latest proposal; distinct 404s (unknown incident / not diagnosed / no proposal yet) |
| `GET /api/v1/patches/{patch_id}` | 200 by patch ID; 404 unknown patch ID |

Example:

```powershell
curl.exe -X POST "http://127.0.0.1:9000/api/v1/incidents/<incident_id>/patches"
curl.exe "http://127.0.0.1:9000/api/v1/incidents/<incident_id>/patch"
curl.exe "http://127.0.0.1:9000/api/v1/patches/<patch_id>"
```

## Database changes

New `patch_proposals` table (FK → `incidents.id`, FK → `diagnoses.id`): id, incident/diagnosis refs, provider, status, affected file/line, problem description, root-cause explanation, nullable proposed diff + `diff_available`, suggested fix, change explanation, suggested-tests JSON, created_at. Verified live in SQLite: 7 proposals after tests, all `pending_review` (6 suggestion-only, 1 with diff). No existing table changed; incident status is untouched by proposal generation.

## Safety controls

- Source files are never edited/overwritten/deleted; patches never applied or executed; uploaded logs/code never executed (tests hash source files before/after and assert equality).
- Source inspection confined to `SENTINELOPS_SOURCE_ROOT`: absolute paths outside the root refused, and a pre-existing relative `../` escape in `ContextRetriever.find_source_file` was found and closed in this phase (now resolves-and-confines, falling back to the confined basename search). Traversal (`../outside.py`) and absolute-outside paths are covered by unit + API tests proving outside content is never read or echoed.
- Unlocatable source → `affected_file: null`, `proposed_diff: null`, labelled suggestion; ambiguous syntax headers → no diff.
- Schema forbids extra fields and any status other than `pending_review`; responses self-describe as `not_applied`/`not_verified`.

## Test results

Command: `backend/.venv/Scripts/python.exe -m pytest -q` from `backend/`.

**88 passed, 0 failed** = 67 Phase 1+2 (unchanged) + 21 new Phase 3 tests (10 unit in `test_fixer.py`, 11 API in `test_patches_api.py`), covering: patch generation from an existing diagnosis, missing incident (404), missing diagnosis (409/404), persistence + retrieval by incident and by patch ID, latest-proposal semantics, unknown-source safety, path-traversal refusal, source-file-unchanged (SHA-256), schema enforcement, and Phase 1/2 endpoint preservation.

## Limitations

- Only one diff template exists (missing colon); all other categories are suggestion-only by design. This is deliberate: inventing values/definitions would violate the no-fabrication rule.
- The offline provider is deterministic rules, not an LLM; the `FixProvider` protocol is the seam for a future provider.
- Suggested tests are text guidance; nothing executes them (Phase 4).
- Live verification on port 9000 follows the Phase 2 pattern: restart the server to pick up the new routes; automated `TestClient` verification is complete.

## Files

New: `app/agents/fixer.py`, `app/agents/fix_rules.py`, `app/schemas/patch.py`, `app/models/patch.py`, `app/routes/patches.py`, `tests/test_fixer.py`, `tests/test_patches_api.py`, this report.
Edited (additive only): `app/config.py` (+`fixer_provider`), `app/database.py`, `app/main.py`, `app/models/__init__.py`, `app/schemas/__init__.py`, `app/agents/__init__.py`, `app/services/context_retriever.py` (traversal confinement + read-only `read_source_lines`), `.env.example`, `README.md`, `backend/README.md`, `docs/architecture.md`.

Phase 1 and Phase 2 behavior is preserved: all 67 prior tests pass unchanged. Stopped after Phase 3 as instructed.
