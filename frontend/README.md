# SentinelOps Frontend (placeholder)

The React frontend is a future phase and is not implemented yet.

Phase 1 delivers the backend only. The API is CORS-configured for local React dev servers:

- Vite: `http://localhost:5173`
- Create React App: `http://localhost:3000`

When the frontend is built, it will:

1. Let a user upload a `.log` / `.txt` file to `POST /api/v1/incidents/upload`.
2. Display the returned incident (`id`, `error_type`, `severity`, `status`).
3. List and retrieve incidents from `GET /api/v1/incidents`.

Until then, use Swagger UI at http://127.0.0.1:8000/docs to exercise the API.
