# SentinelOps — Phase 2 Completion Report (AI Diagnoser Agent)

**Date:** 2026-12-04
**Scope:** Modular Diagnoser Agent, log + source retrieval, root-cause categories, confidence scoring, Pydantic-validated JSON, persisted diagnose API, pytest coverage. No automatic code fixing (Phase 3, untouched).
**Server safety:** the user's FastAPI server on port 9000 was never started, stopped, restarted, or overwritten by the agent. Initial verification ran in-process (`TestClient`); live endpoint verification followed after the owner restarted the server (see *Live API verification* below).

## Design decisions (confirmed with the user)

| Decision | Choice |
|---|---|
| Engine | Pluggable: deterministic offline provider by default (no API key/network); future LLM providers implement the same interface via `SENTINELOPS_DIAGNOSER_PROVIDER` |
| Trigger | On-demand `POST /api/v1/incidents/{id}/diagnose`, persisted; Phase 1 upload behavior unchanged |
| Source retrieval | Search configured `SENTINELOPS_SOURCE_ROOT` (default: repo root) for traceback-referenced files; log-only fallback when missing |

## What was built

| File | Purpose |
|---|---|
| `backend/app/agents/diagnoser.py` | `DiagnoserAgent`: retriever → provider → validated `DiagnosisResult`; injectable provider/retriever |
| `backend/app/agents/providers.py` | `DiagnosisProvider` protocol, `OfflineRuleBasedProvider`, deterministic confidence scoring, `get_provider()` (unknown names raise `ValueError`) |
| `backend/app/agents/rules.py` | Root-cause rules per exception family with entity extraction (variable/module/key/attribute/file) |
| `backend/app/services/context_retriever.py` | Stored-log reading with metadata fallback; traceback frame extraction; source search confined to the source root; snippets around failing lines |
| `backend/app/schemas/diagnosis.py` | `DiagnosisResult`/`DiagnosisResponse`, `EvidenceItem`, `SourceLocation` (Pydantic v2, confidence `0..1`, extra fields forbidden) |
| `backend/app/models/diagnosis.py` | `diagnoses` table (FK to incidents, JSON-text evidence/checks, re-diagnosis history) |
| `backend/app/routes/diagnoses.py` | `POST /{incident_id}/diagnose` (201) and `GET /{incident_id}/diagnosis` (latest); incident `detected → diagnosed` on persist |
| `backend/app/config.py`, `.env.example` | `diagnoser_provider`, `source_root` (+ `source_path`), `diagnosis_context_lines`, `max_source_file_bytes` |
| `backend/tests/test_diagnoser.py`, `test_diagnosis_api.py` | 36 new tests (26 unit + 10 API) |

## Requirement-by-requirement verification

1. **Modular agent** — ✓ agent / providers / rules / retriever / schemas / model / routes are separate modules; provider and retriever are constructor-injectable (unit-tested with a stub retriever).
2. **Retrieve incident logs and source code** — ✓ stored log read from `uploads/`; traceback `File "...", line N` frames resolved under the source root (exact path first, then bounded basename search skipping `.venv`/`.git`/`uploads`); up to 3 snippets (failing frame first). Verified by `test_source_retrieval_finds_file_and_snippet` and `test_diagnose_uses_retrieved_source` (confidence ≥ 0.85 with real source).
3. **Root causes for Python errors** — ✓ 14 categories: `undefined_name`, `missing_dependency`, `type_mismatch`, `invalid_value`, `missing_attribute`, `missing_key`, `index_out_of_range`, `division_by_zero`, `missing_file`, `syntax_error`, `permission_denied`, `external_failure`, `assertion_failure`, `unknown`. All 13 parametrized category tests pass; entities appear in the root-cause text (e.g. `total_price`, module, key).
4. **Confidence 0–1** — ✓ deterministic: category base +0.08 entity, +0.07 frames, +0.08 snippet, +0.05 entity-on-failing-line; clamped to [0, 0.97]; unknown errors stay ≤ 0.2. Monotonicity tested (`test_traceback_and_snippet_raise_confidence`); bounds tested for every sampled type; Pydantic rejects 1.5 / −0.1.
5. **Structured, schema-validated JSON** — ✓ `DiagnosisResult.model_validate` runs inside the agent on every diagnosis; the API returns `DiagnosisResponse`; `extra="forbid"` blocks stray fields (including any patch field).
6. **Evidence and explanations** — ✓ every diagnosis carries an `exception` evidence item, a `traceback_frame` item when frames exist, `source_snippet` items with file/line/content when source is found, and `missing_source`/`missing_log` items for gaps; `explanation` narrates cause + location (+ retrieved line when available). Sample persisted row: category `undefined_name`, confidence 0.87, `app.py` line 10.
7. **Missing files / unknown errors safe** — ✓ missing stored log falls back to incident metadata (`test_missing_stored_log_falls_back_safely`); missing source returns 201 with `missing_context` (`test_diagnose_missing_source_still_succeeds`); INFO-only and custom `PaymentError` logs return `unknown`/`insufficient_evidence` without crashing. Absolute traceback paths outside the source root are refused. Retrieved code is never executed.
8. **Unit tests** — ✓ 36 new pytest tests (below).
9. **Phase 1 preserved** — ✓ all 31 pre-existing tests pass unchanged; no Phase 1 file behavior altered (only additive config fields, one new router registration, one new `init_db` import).
10. **No automatic code fixing** — ✓ response/schema contain no patch/fix fields (`test_result_has_no_code_fix_fields`, API assertion); `suggested_checks` are human diagnostic checks only.

## Test results

Command: `backend/.venv/Scripts/python.exe -m pytest -v` from `backend/` (unsandboxed shell, same as Phase 1 verification).

**67 passed, 0 failed** — 31 Phase 1 (health 3, incidents 10, log parser 18) + 26 diagnoser unit + 10 diagnosis API.

Highlights: diagnose creates + persists + reads back a diagnosis; unknown incident 404 on both new routes; diagnosis-before-diagnose 404 with "not been diagnosed yet"; re-diagnosis returns the latest; incident status transitions to `diagnosed` with Phase 1 fields intact.

Persistence spot-check (direct SQLite read): `diagnoses` table present with rows grouped as `undefined_name` 0.87 ×5, `invalid_value` 0.71, `unknown` 0.12; 6 incidents in `diagnosed` status after the test runs.

## Live API verification (post-completion)

Verified against the running server on port 9000 after the owner restarted it with the Phase 2 build (no server was restarted automatically by the agent):

| Check | Result |
|---|---|
| `POST /api/v1/incidents/{incident_id}/diagnose` | **201 Created** — diagnosis persisted |
| `GET /api/v1/incidents/{incident_id}/diagnosis` | **200 OK** — latest diagnosis returned with root cause, category, confidence, evidence, and suggested checks |
| Independent read-only re-check | `GET .../diagnosis` for a `diagnosed` incident returned 200 with a complete `DiagnosisResponse` (example: category `invalid_value`, confidence 0.64) |

This supersedes the earlier note that port 9000 still ran the pre-Phase-2 build.

## Honest limitations

- The offline provider is deterministic rules, **not** an LLM. It explains common Python exceptions well but cannot reason beyond its patterns; custom exceptions land in `unknown` with attached evidence. The LLM seam (`DiagnosisProvider` protocol + `get_provider`) is ready for Phase 2.5/3 wiring but no LLM is configured or called today.
- Source search matches by path/basename only (no import-graph or AST analysis); ambiguous basenames resolve to the shallowest path and only the chosen snippet is cited.
- Confidence scores are heuristic evidence weights, not calibrated probabilities.

## Files changed

New: `app/agents/` (3 files), `app/services/context_retriever.py`, `app/schemas/diagnosis.py`, `app/models/diagnosis.py`, `app/routes/diagnoses.py`, `tests/test_diagnoser.py`, `tests/test_diagnosis_api.py`, this report.
Edited (additive): `app/config.py`, `app/database.py`, `app/main.py`, `app/models/__init__.py`, `app/schemas/__init__.py`, `.env.example`, `backend/README.md`, `README.md`, `docs/architecture.md`.
