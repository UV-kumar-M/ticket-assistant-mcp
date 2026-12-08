# Architecture

Support ticket system: a FastAPI API in `backend/` and a React SPA in `frontend/`. Employees file and follow their own tickets. Agents manage every ticket and user. Feature work is specified under `specs/` before implementation (constitution → specify → plan → tasks → implement). The constitution is `.specify/memory/constitution.md`.

## Directory structure

```text
ticket-app-sdd/
├── backend/
│   ├── app/            # config, database, models, schemas, auth, exceptions, routes, seed
│   ├── alembic/        # migration env and version scripts
│   └── tests/          # pytest + httpx against tmp_path SQLite
├── frontend/
│   └── src/
│       ├── api/        # client.ts and endpoint wrappers
│       ├── hooks/      # async state and AbortController cleanup
│       ├── components/ # common primitives and ticket feature UI
│       └── types/      # TypeScript contracts aligned with the API
├── specs/              # per-feature spec, plan, tasks, and contracts
└── docs/               # this guide
```

SQLite file for local runs: `backend/tickets.db`. Secrets stay in `backend/.env` (`SECRET_KEY` required). The SPA reads `VITE_API_BASE_URL` (default `http://127.0.0.1:8000`).

## Database and Alembic

SQLAlchemy 2.0 models (`User`, `Ticket`, `Comment`, `AssistantApproval`) live in `backend/app/models.py`. `app/database.py` exposes the engine, `SessionLocal`, and `get_db()`. Schema changes are Alembic revisions only (`render_as_batch=True` for SQLite). Application startup does not call `create_all()`.

```powershell
cd backend
uv run python -m alembic upgrade head
uv run python -m app.seed
```

Tests override `get_db` onto a disposable SQLite file under `tmp_path` and do not write `tickets.db`.

## MCP ticket assistant

`POST /ai/assistant` runs a bounded model/MCP tool loop over exactly three server-owned tools (`search_tickets`, `get_ticket`, `add_comment`). Each request builds an in-process server bound to the caller's session and identity, so RBAC and ticket ownership are enforced in the tool queries rather than by the model. Ticket text is treated as untrusted data.

Writes are two-step: the model can only create a pending row in `assistant_approvals`; a separate explicit approval request performs the atomic `pending -> used` transition and inserts exactly one caller-authored comment. See [`docs/assistant-trust-boundary.md`](assistant-trust-boundary.md) for the party/capability matrix, approval lifecycle, and logging rules.

## JWT auth, RBAC, and ownership

Passwords are hashed with Argon2id (`pwdlib`) and never returned. `POST /auth/token` issues an HS256 JWT (PyJWT). Protected routes resolve the caller from the bearer token and confirm that user still exists.

| Role | Access |
| --- | --- |
| `employee` | Own tickets and their comments. Cannot delete a ticket or change `status`. |
| `agent` | All tickets, status changes, deletes, and `/users`. |

`reporter_id` and comment `author_id` come from the token subject, not the body. Public `POST /auth/register` always stores `role="employee"`. Missing credentials are 401 with `WWW-Authenticate: Bearer`. A valid user who lacks permission is 403.

## RFC 9457 errors

Handlers in `backend/app/exceptions.py` respond with `Content-Type: application/problem+json` (type, title, status, detail). The frontend parser in `src/api/client.ts` reads that body and surfaces it through hooks and `ErrorBanner`.

## Frontend data flow

`App.tsx` switches views. Feature components call hooks (`useTickets`, `useTicketDetail`, `useUsers`). Hooks call `src/api/*`, which uses `client.ts`. Types in `src/types/api.ts` match backend schemas. Each request passes an `AbortSignal` and is cancelled on unmount.

## Run and test

Backend (PowerShell, from `backend/`):

```powershell
uv sync
.\.venv\Scripts\Activate.ps1
Copy-Item .env.example .env
uv run python -m alembic upgrade head
uv run python -m uvicorn app.main:app --reload
uv run python -m pytest -v
uv run python -m ruff check .
```

Frontend (from `frontend/`):

```powershell
npm install
npm run dev
npm run lint
npm run build
npm run test:e2e
```

Playwright E2E runs on the Microsoft Edge channel. API tests and E2E must pass before a pull request merges.
