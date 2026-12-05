# SentinelOps Frontend — React Dashboard (Phase 6)

React 18 + Vite single-page dashboard. It was created in Phase 6 because
the previous frontend was a placeholder with no framework configured —
there is no second competing frontend.

## Run

```powershell
# Backend first (from ../backend): uvicorn app.main:app --port 8000
cd frontend
npm install
npm run dev        # http://127.0.0.1:5173
npm run build      # production build into dist/
```

Vite proxies `/api` (including the WebSocket upgrade) and `/health` to
`http://127.0.0.1:8000`. Set `VITE_API_BASE_URL` only when the backend
runs elsewhere.

## Pages (hash-routed)

| Page | Data source |
|---|---|
| Overview | `GET /api/v1/dashboard/overview` + live event feed |
| Live Monitoring | `GET/POST /api/v1/monitoring/*` (start/stop/poll, sources, events, errors) |
| Incidents | `GET /api/v1/incidents?search=&severity=&status=` + detail, diagnose, start workflow |
| AI Agent Workflow | `GET /api/v1/workflows`, detail/history, retry/cancel |
| Patch Review | `GET /api/v1/workflows/{id}/report`, approve/reject (reviewer required) |
| Analytics | `GET /api/v1/dashboard/analytics` (14-day trend, distributions) |

All metrics come from the real backend; empty states are shown when no
data exists — nothing is hardcoded. The header shows WebSocket state;
the client reconnects with exponential backoff (1s → 15s). Approval
records a decision only and never applies or deploys a patch.

## Tests

No frontend unit-test runner is configured; verification is
`npm run build` (succeeds) plus the backend dashboard/WebSocket tests in
`../backend/tests/test_dashboard.py` and `test_websocket.py`.
