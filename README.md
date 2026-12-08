# Support Ticket App

A support ticket system with end-to-end SLA tracking and AI assistance, built with **Spec-Driven
Development** (constitution → specify → plan → tasks → implement). Employees file and follow their
own tickets; agents manage every ticket and user. Tickets get an SLA due date at creation from
priority (`critical` 4h, `high` 8h, `medium` 24h, `low` 72h, weekday-only business hours), plus
`is_overdue`/`sla_state` indicators and a role-scoped `GET /tickets/sla-summary`.

**AI features (Day 14):** `POST /ai/triage` suggests a category, priority, and draft reply with a
safe manual fallback; `POST /ai/chat` streams a plain-text support assistant response. Emails and
phone numbers are PII-masked (`[EMAIL]`/`[PHONE]`) before any external provider call, and transient
AI failures degrade gracefully. A 20-ticket offline evaluation scores structured-output validity,
category accuracy, token usage, and latency (`backend/eval/run_eval.py` → `backend/eval/report.json`).

**MCP Ticket Assistant (Day 15):** `POST /ai/assistant` runs an in-process MCP Python SDK v2 server
exposing `search_tickets`, `get_ticket`, and approval-gated `add_comment` tools. A bounded
`assistant_max_steps` provider/tool loop treats ticket and tool content as untrusted data
(PII-masked and marker-escaped) and records structured tool-call audit logs. Proposed comments are
never written directly: the server stores an atomic single-use human approval in
`assistant_approvals`, and only an explicit approve decision posts the comment.

**Stack:** FastAPI + SQLAlchemy 2.0 + Alembic + SQLite (`backend/`), React 19 + TypeScript strict +
Vite (`frontend/`). JWT bearer auth (HS256), Argon2id passwords, RFC 9457 Problem Details errors.
AI uses Groq's OpenAI-compatible API (`openai` SDK, configurable via `GROQ_API_KEY`/`GROQ_MODEL`).

## Directory layout

```text
ticket-assistant-mcp/
├── backend/                  # FastAPI API, Alembic migrations, pytest suite, SPEC.md/openapi.json
│   ├── app/ai/               # Triage, streaming support chat, PII masking
│   │   └── assistant/        # MCP Ticket Assistant agent/server/approvals/audit
│   └── eval/                 # 20-ticket synthetic set, run_eval.py, report.json
├── frontend/                 # React SPA, typed API client, hooks, Playwright E2E tests
├── specs/001-sla-tracking/   # SLA feature spec, plan, tasks, data model, quickstart, contract
├── specs/002-ai-triage-streaming/ # AI triage/chat feature artifacts and contracts
├── specs/003-mcp-ticket-assistant/ # MCP assistant spec artifacts and scenario-log.md
├── docs/                     # architecture.md and assistant-trust-boundary.md
├── .cursor/rules/            # Cursor rules: backend-fastapi, frontend-react, project-conventions
└── AGENTS.md                 # Repo map, commands, and cross-cutting gotchas
```

Package-specific rules live in `backend/AGENTS.md` and `frontend/AGENTS.md`. The API contract is
`backend/SPEC.md` + `backend/openapi.json`; the non-negotiable delivery/security rules are in
`.specify/memory/constitution.md`.

## Local setup & run

### Backend (`backend/`)

Requires Python 3.14+ and [uv](https://docs.astral.sh/uv/).

```powershell
cd backend
uv sync
Copy-Item .env.example .env        # then set SECRET_KEY (required; app fails without it)
uv run python -m alembic upgrade head   # create/upgrade tickets.db
uv run python -m app.seed               # idempotent demo data
uv run python -m uvicorn app.main:app --reload
```

Set `GROQ_API_KEY` in `.env` to enable AI features; `GROQ_MODEL` defaults to
`llama-3.3-70b-versatile`. Without a key, `/ai/triage` returns the manual fallback and `/ai/chat`
returns a friendly unavailable message.

API: <http://127.0.0.1:8000> · Swagger UI: <http://127.0.0.1:8000/docs> · Health: `/health`

### Frontend (`frontend/`)

Requires Node.js 20+ and npm.

```powershell
cd frontend
npm install
Copy-Item .env.example .env        # VITE_API_BASE_URL=http://127.0.0.1:8000
npm run dev
```

App: <http://127.0.0.1:5173>

## Seeded demo accounts

Development-only credentials; never reuse them in a deployed environment.

| Email | Password | Role |
| --- | --- | --- |
| `ada@example.com` | `employee-ada-2026` | `employee` |
| `grace@example.com` | `agent-grace-2026` | `agent` |

## Verification

```powershell
# Backend (from backend/)
uv run python -m pytest -v        # 138 backend tests (110 existing + 20 assistant + 8 scenarios)
uv run python -m pytest tests/test_assistant_scenarios.py -v -m scenario
uv run python -m ruff check .
uv run python -m bandit -r app
uv run python -m pip_audit
# 20-ticket AI evaluation (requires GROQ_API_KEY; writes the scored report)
uv run python -m eval.run_eval --input eval/synthetic_tickets.json --output eval/report.json

# Frontend (from frontend/)
npm run lint                      # ESLint
npm run build                     # tsc -b + vite build
npm run test:e2e                  # Playwright, Microsoft Edge channel, 4 SLA/auth tests
```

E2E tests start the backend and frontend automatically and use an isolated `e2e_tickets.db`.
The AI evaluation scores all 20 synthetic tickets and fails the command if structured-output
validity drops below 95%, category accuracy below 80%, or any ticket errors; it also reports token
usage and mean/p95 latency in `eval/report.json`.

## Pull request

MCP Ticket Assistant (Day 15) delivery for `ticket-assistant-mcp` (PR link TBD).
