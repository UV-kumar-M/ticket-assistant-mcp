# Secure Ticket API

A persistent, spec-driven REST API for managing support tickets, users, and threaded
comments. Built with **FastAPI**, **SQLAlchemy 2.0**, **Alembic**, **Argon2id**
(`pwdlib`), and **PyJWT**, backed by SQLite.

The API contract lives in [`SPEC.md`](SPEC.md) and the exported OpenAPI 3.1 document
[`openapi.json`](openapi.json). Both are treated as the source of truth. The security
model and threat-by-threat mitigations are documented in [`THREATS.md`](THREATS.md).

---

## Overview

The Ticket API lets employees and agents:

- Register with unique, case-insensitive email addresses and Argon2id-hashed passwords.
- Authenticate with stateless HS256 JWT bearer tokens.
- Create, list, filter, update, and delete support tickets according to their role.
- Track a ticket's lifecycle (`open`, `in_progress`, `resolved`, `closed`) and priority
  (`low`, `medium`, `high`, `critical`).
- Track SLA due dates computed once at creation from priority using weekday-only
  business hours (`critical` 4h, `high` 8h, `medium` 24h, `low` 72h), exposed as
  `sla_due_at`, `is_overdue`, and `sla_state` on ticket responses.
- Read a role-scoped SLA summary (`total`, `overdue`, `due_soon`, `on_track`) from
  `GET /tickets/sla-summary`.
- Post and page through threaded comments on accessible tickets.
- Consume consistent, machine-readable errors using
  [RFC 7807 / 9457 Problem Details](https://www.rfc-editor.org/rfc/rfc9457).

Highlights:

- **Authentication required** — every route except `GET /health`,
  `POST /auth/register`, and `POST /auth/token` requires a valid bearer token.
- **Role-based access control** — `employee` users only see their own tickets and cannot
  change ticket status or delete tickets; `agent` users manage all tickets and users.
- **Argon2id password storage** — passwords are salted and hashed with `pwdlib`; plaintext
  and hashes are never stored in logs or returned by the API.
- **Persistent storage** — data survives restarts in `tickets.db`.
- **Migration-managed schema** — no `create_all()` in the application; schema changes go
  through Alembic.
- **Pagination everywhere** — every list endpoint returns `items`, `total`, `limit`, and
  `offset`, with `total` computed before slicing.
- **Server-side filtering** — tickets can be filtered by `status` and `priority`.
- **SLA tracking** — due dates are stored per ticket, `is_overdue`/`sla_state` are
  derived at response time, and the summary counts partition cleanly
  (`total == overdue + due_soon + on_track`).
- **Isolated tests** — integration and AuthZ matrix tests run against a disposable SQLite
  database under `tmp_path`, never touching `tickets.db`.
- **Idempotent seed data** — synthetic users, tickets, and comments can be seeded safely
  multiple times.

---

## Tech Stack

| Area | Tooling |
| --- | --- |
| Language | Python 3.14+ |
| Web framework | FastAPI |
| ASGI server | Uvicorn |
| ORM | SQLAlchemy 2.0 (`DeclarativeBase`, `Mapped`, `mapped_column`) |
| Validation / serialization | Pydantic v2 + `pydantic-settings` |
| Password hashing | `pwdlib[argon2]` (Argon2id) |
| Tokens | `PyJWT` (HS256) |
| Migrations | Alembic (`render_as_batch=True` for SQLite) |
| Database | SQLite (`sqlite:///./tickets.db`) |
| Testing | pytest, httpx (via FastAPI `TestClient`) |
| Linting / SAST / audit | ruff, bandit, pip-audit |
| Dependency management | uv |

---

## Directory Structure

```text
ticket-app-secure/
├── app/
│   ├── __init__.py
│   ├── config.py       # Typed settings, SecretStr SECRET_KEY, CORS origins
│   ├── database.py     # Engine, SessionLocal, Base, get_db() dependency
│   ├── models.py       # ORM models: User, Ticket, Comment
│   ├── schemas.py      # Pydantic v2 schemas, enums, pagination envelope
│   ├── auth.py         # Argon2id hashing, JWT encode/decode, CurrentUser, AgentUser
│   ├── exceptions.py   # Domain errors + RFC 7807 problem+json handlers
│   ├── main.py         # FastAPI app, routes, CORS, exception handlers
│   ├── sla.py          # Pure weekday-only SLA due-date and classification helpers
│   └── seed.py         # Idempotent synthetic data seeder
├── alembic/
│   ├── env.py          # Migration environment (batch mode for SQLite)
│   └── versions/       # Versioned migration scripts
├── tests/
│   ├── test_api.py     # CRUD, pagination, Problem Details, AuthZ matrix, SLA, seed tests
│   └── test_sla.py     # Pure SLA calculation/classification unit tests
├── alembic.ini         # Alembic configuration
├── openapi.json        # Exported OpenAPI 3.1 contract
├── pyproject.toml      # Project metadata and dependencies
├── SPEC.md             # API specification and acceptance criteria
├── AGENTS.md           # Engineering rules and project conventions
├── THREATS.md          # Five-threat security model and mitigations
├── .env.example        # Placeholder environment configuration
└── README.md
```

Generated or local-only artifacts (`.venv/`, `*.db`, caches, `.env`) are ignored via
`.gitignore`.

---

## Environment Setup

### Prerequisites

- Python **3.14+**
- [uv](https://docs.astral.sh/uv/) installed

### Install dependencies

From the project root:

```powershell
uv sync
```

This creates `.venv/` and installs runtime dependencies plus the `dev` group
(`pytest`, `httpx`, `ruff`, `bandit`, `pip-audit`). The commands below invoke the
environment's interpreter through `uv`, so activation is optional.

### Configure `.env`

`SECRET_KEY` is required and has no default. Create a local `.env` from the example and
generate a strong random value:

```powershell
Copy-Item .env.example .env
uv run python -c "import secrets; print(secrets.token_hex(32))"
```

Paste the output into `.env`:

```dotenv
SECRET_KEY=replace-with-the-generated-64-character-hex-value
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30
```

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `SECRET_KEY` | Yes | — | HS256 signing key. Loaded as `SecretStr`; never hardcode or commit it. |
| `ALGORITHM` | No | `HS256` | JWT signing algorithm. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | No | `30` | Access-token lifetime in minutes. |
| `CORS_ORIGINS` | No | local Vite origins | JSON array of explicitly allowed browser origins. |
| `GROQ_API_KEY` | No | — | Provider key for live AI triage/chat/assistant calls. Missing key yields safe fallbacks, not failures. |
| `GROQ_MODEL` | No | `llama-3.3-70b-versatile` | Provider model used by AI endpoints. |
| `AI_TIMEOUT_SECONDS` | No | `12` | Per-provider-call timeout. |
| `ASSISTANT_MAX_STEPS` | No | `8` | Maximum model turns per `POST /ai/assistant` request. |
| `ASSISTANT_APPROVAL_TTL_SECONDS` | No | `600` | Lifetime of a pending assistant comment approval. |

> **Never commit `.env`.** It is listed in `.gitignore`. The repository ships only
> `.env.example` with a placeholder value. Tests set their own `SECRET_KEY` before
> importing the application, so they do not need a local `.env`.

---

## Running Database Migrations

Apply all Alembic migrations to create or upgrade the local SQLite schema:

```powershell
uv run python -m alembic upgrade head
```

This creates `tickets.db` if it does not exist.

### SLA backfill

The `add_sla_due_at_to_tickets` revision (`c4a1f0b7e2d9`) adds
`tickets.sla_due_at` as a nullable `DateTime(timezone=True)`, backfills every existing
row from its `created_at` + `priority` using the same weekday-only business-hour rule as
the application, then alters the column to `NOT NULL`. Its downgrade drops the column.
The backfill helper is intentionally self-contained so historical migrations keep
working even if application code changes later.

To create a new migration after changing ORM models:

```powershell
uv run python -m alembic revision --autogenerate -m "describe change"
uv run python -m alembic upgrade head
```

The migration environment enables `render_as_batch=True` so SQLite schema alterations
work reliably. Review autogenerated scripts before committing them.

---

## Seeding Synthetic Data

Populate the database with synthetic users, tickets across multiple statuses and
priorities, and comments:

```powershell
uv run python -m app.seed
```

The seeder is **idempotent**: re-running it only creates missing records and prints how
many of each entity were added. All seed emails use `@example.com`. Each seeded ticket
also receives `sla_due_at = calculate_sla_due_at(created_at, priority)`, so SLA badges and
summaries work immediately after seeding. Expected first-run output:

```text
Seed complete: 4 users, 8 tickets, and 6 comments created.
```

A second run reports zeros for all entities.

### Development-only seeded accounts

All seeded passwords are hashed with Argon2id before storage and are **only for local
development and tests**. Never reuse them in a deployed environment.

| Email | Password | Role |
| --- | --- | --- |
| `ada@example.com` | `employee-ada-2026` | `employee` |
| `linus@example.com` | `employee-linus-2026` | `employee` |
| `grace@example.com` | `agent-grace-2026` | `agent` |
| `alan@example.com` | `agent-alan-2026` | `agent` |

---

## Starting the Server

```powershell
uv run python -m uvicorn app.main:app --reload
```

The API is available at:

- **Base URL:** <http://127.0.0.1:8000>
- **Swagger UI:** <http://127.0.0.1:8000/docs>
- **ReDoc:** <http://127.0.0.1:8000/redoc>

Start the server from the project root so the relative SQLite path
(`sqlite:///./tickets.db`) resolves correctly.

---

## Authentication Flow

Passwords are hashed with **Argon2id** (`pwdlib.PasswordHash.recommended()`) using a
fresh random salt per password. Login issues a stateless **HS256 JWT** with these
claims:

| Claim | Meaning |
| --- | --- |
| `sub` | Stringified `users.id` |
| `role` | `employee` or `agent` |
| `iat` | Issued-at time (UTC epoch) |
| `exp` | Expiry time (UTC epoch, `iat + 30 min` by default) |

Send the token on every protected request:

```http
Authorization: Bearer <access_token>
```

### 1. Register a public account

`POST /auth/register` always creates an **`employee`**. Any attempted `role` field in
the request body is ignored.

```powershell
curl.exe -X POST http://127.0.0.1:8000/auth/register `
  -H "Content-Type: application/json" `
  -d '{\"name\":\"Ada Example\",\"email\":\"ada@example.com\",\"password\":\"employee-ada-2026\"}'
```

```json
{
  "id": 1,
  "name": "Ada Example",
  "email": "ada@example.com",
  "role": "employee",
  "created_at": "2026-12-04T10:00:00Z"
}
```

The response never includes `password` or `password_hash`. Duplicate emails return
`409 Conflict`.

### 2. Log in and obtain a token

`POST /auth/token` accepts an OAuth2 password form where `username` is the email
address. Invalid credentials always return a generic `401` (`"Incorrect email or
password."`) so valid accounts cannot be enumerated.

```powershell
curl.exe -X POST http://127.0.0.1:8000/auth/token `
  -H "Content-Type: application/x-www-form-urlencoded" `
  -d "username=ada@example.com&password=employee-ada-2026"
```

```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer"
}
```

### 3. Inspect the current identity

`GET /auth/me` returns the authenticated `UserResponse` derived from the JWT subject:

```powershell
curl.exe http://127.0.0.1:8000/auth/me `
  -H "Authorization: Bearer <access_token>"
```

Tampered, malformed, expired, or deleted-user tokens return `401 Unauthorized` with
`WWW-Authenticate: Bearer`.

---

## Role-Based Access Control

Two roles are supported. The public registration endpoint creates employees; agents are
created by an existing agent through `POST /users`.

| Capability | `employee` | `agent` |
| --- | --- | --- |
| `GET /auth/me` | ✅ own profile | ✅ own profile |
| `POST /users` | ❌ `403` | ✅ `201` |
| `GET /users` | ❌ `403` | ✅ `200` |
| `POST /tickets` | ✅ own ticket (`201`) | ✅ own ticket (`201`) |
| `GET /tickets` | ✅ own tickets only | ✅ all tickets |
| `GET /tickets/{id}` | ✅ own, ❌ others (`403`) | ✅ any |
| `PATCH /tickets/{id}` | ✅ own title/description/priority; ❌ `status` (`403`); ❌ others (`403`) | ✅ any ticket, including `status` |
| `DELETE /tickets/{id}` | ❌ `403` (even own) | ✅ `204` |
| `POST /tickets/{id}/comments` | ✅ own, ❌ others (`403`) | ✅ any |
| `GET /tickets/{id}/comments` | ✅ own, ❌ others (`403`) | ✅ any |

The full endpoint-by-role matrix is defined in [`SPEC.md`](SPEC.md) Section 4.

Ownership is always derived server-side: `reporter_id` comes from the JWT `sub`, not
from the request body, and comment `author_id` comes from the JWT `sub` as well. Any
client-supplied `reporter_id` or `author_id` is ignored.

Unauthenticated requests to protected routes return `401` with
`WWW-Authenticate: Bearer`. Authenticated but unauthorized requests return `403`.

---

## Key Endpoints

| Method | Path | Auth | Description | Success |
| --- | --- | --- | --- | --- |
| `GET` | `/health` | Public | Liveness check | `200` |
| `POST` | `/auth/register` | Public | Register an `employee` account | `201` |
| `POST` | `/auth/token` | Public | Exchange email/password for a bearer token | `200` |
| `GET` | `/auth/me` | Bearer | Current authenticated user | `200` |
| `POST` | `/users` | Agent | Create a user (`employee` or `agent`) | `201` |
| `GET` | `/users` | Agent | List users (paginated) | `200` |
| `POST` | `/tickets` | Bearer | Create a ticket owned by the caller | `201` |
| `GET` | `/tickets` | Bearer | List role-scoped tickets (paginated + filters) | `200` |
| `GET` | `/tickets/sla-summary` | Bearer | Role-scoped SLA counts | `200` |
| `GET` | `/tickets/{ticket_id}` | Bearer + access | Ticket with reporter and comments | `200` |
| `PATCH` | `/tickets/{ticket_id}` | Bearer + access | Partial update (agent-only `status`) | `200` |
| `DELETE` | `/tickets/{ticket_id}` | Agent | Delete a ticket and cascade comments | `204` |
| `POST` | `/tickets/{ticket_id}/comments` | Bearer + access | Add a comment as the caller | `201` |
| `GET` | `/tickets/{ticket_id}/comments` | Bearer + access | List comments (paginated) | `200` |

### Create a ticket

`reporter_id` is not accepted from the client; it is derived from the bearer token.

```powershell
curl.exe -X POST http://127.0.0.1:8000/tickets `
  -H "Authorization: Bearer <access_token>" `
  -H "Content-Type: application/json" `
  -d '{\"title\":\"Cannot reset password\",\"description\":\"The reset link expires immediately.\",\"priority\":\"high\"}'
```

```json
{
  "id": 1,
  "title": "Cannot reset password",
  "description": "The reset link expires immediately.",
  "status": "open",
  "priority": "high",
  "reporter_id": 1,
  "created_at": "2026-12-04T10:00:00Z",
  "updated_at": "2026-12-04T10:00:00Z",
  "sla_due_at": "2026-12-04T18:00:00Z",
  "is_overdue": false,
  "sla_state": "on_track"
}
```

- `title` is 3–120 characters; `description` is 1–2000 characters.
- `priority` defaults to `medium`; `status` defaults to `open`.
- Employees may not change `status` after creation; agents may.

### SLA tracking

`POST /tickets` records `sla_due_at` once from the creation time and priority:

| Priority | Business hours | Notes |
| --- | --- | --- |
| `critical` | 4 | Hour targets counted only Monday–Friday (UTC) |
| `high` | 8 | Saturday/Sunday are skipped entirely |
| `medium` | 24 | A full weekday counts as 24 business hours |
| `low` | 72 | Weekend starts roll forward to Monday 00:00 UTC |

`GET /tickets`, `POST /tickets`, `PATCH /tickets/{id}`, and `GET /tickets/{id}` include
`is_overdue` and `sla_state` derived at response time from one evaluation instant:

- `overdue` — status is not `resolved`/`closed` and now is strictly later than
  `sla_due_at`.
- `due_soon` — active, not overdue, and `0 < sla_due_at - now <= 4 hours`.
- `on_track` — everything else (including resolved/closed tickets).

Fetch the role-scoped summary (employees see only their own tickets; agents see all):

```powershell
curl.exe http://127.0.0.1:8000/tickets/sla-summary `
  -H "Authorization: Bearer <access_token>"
```

```json
{
  "total": 12,
  "overdue": 2,
  "due_soon": 1,
  "on_track": 9
}
```

`total` always equals `overdue + due_soon + on_track`.

### Pagination

Every list endpoint accepts:

| Query param | Type | Default | Constraints |
| --- | --- | --- | --- |
| `limit` | integer | `10` | `1`–`100` |
| `offset` | integer | `0` | `>= 0` |

List responses use a consistent envelope:

```json
{
  "items": [],
  "total": 8,
  "limit": 10,
  "offset": 0
}
```

`total` always reflects the number of matching records **before** `limit`/`offset` are
applied, and for employees it is scoped to their own tickets.

### Filtering tickets

`GET /tickets` supports optional `status` and `priority` filters, which can be combined:

```http
GET /tickets?status=open&priority=high&limit=10&offset=0
Authorization: Bearer <access_token>
```

- `status`: `open` | `in_progress` | `resolved` | `closed`
- `priority`: `low` | `medium` | `high` | `critical`

Invalid enum values or pagination bounds return `422`.

### Ticket detail

`GET /tickets/{ticket_id}` returns the ticket fields plus the nested `reporter` object
and a `comments` array ordered by `created_at` ascending. Employees may only read their
own tickets; cross-user reads return `403`.

### Update and delete

`PATCH /tickets/{ticket_id}` accepts any subset of `title`, `description`, `status`, and
`priority`. Omitted fields are left unchanged and `updated_at` is refreshed. Employees
may update their own tickets but supplying `status` returns `403`.

```http
PATCH /tickets/1
Authorization: Bearer <agent_access_token>
Content-Type: application/json

{ "status": "in_progress" }
```

`DELETE /tickets/{ticket_id}` requires an agent, returns `204 No Content` with an empty
body, and cascades the deletion to the ticket's comments.

### Comments

`author_id` is not accepted from the client; it is derived from the bearer token.

```powershell
curl.exe -X POST http://127.0.0.1:8000/tickets/1/comments `
  -H "Authorization: Bearer <access_token>" `
  -H "Content-Type: application/json" `
  -d '{\"body\":\"I can reproduce this consistently.\"}'
```

- The caller must own the ticket or be an agent (`403` otherwise).
- `body` is required, 1–1000 characters.
- `GET /tickets/{ticket_id}/comments` is paginated and ordered by `created_at`
  ascending.

---

## Error Responses (RFC 7807 Problem Details)

All `400`, `401`, `403`, `404`, `405`, `409`, `422`, and `500` responses use
`Content-Type: application/problem+json` with a consistent shape:

```json
{
  "type": "https://example.com/problems/forbidden",
  "title": "Forbidden",
  "status": 403,
  "detail": "Not authorized to access another user's ticket.",
  "instance": "/tickets/2"
}
```

| Field | Meaning |
| --- | --- |
| `type` | Stable problem-type URI |
| `title` | Short, human-readable summary |
| `status` | HTTP status code |
| `detail` | Human-readable explanation for this occurrence |
| `instance` | Request path where the problem occurred |

`401` responses additionally include `WWW-Authenticate: Bearer`.

Validation failures (`422`) include an `errors` array:

```json
{
  "type": "https://example.com/problems/validation-error",
  "title": "Validation Error",
  "status": 422,
  "detail": "Request validation failed.",
  "instance": "/tickets",
  "errors": [
    {
      "field": "title",
      "message": "String should have at least 3 characters",
      "type": "string_too_short"
    }
  ]
}
```

Unhandled exceptions return a generic `500` problem body (`internal-error`) without
leaking stack traces or internal SQL details. Framework-raised HTTP errors (for example
`405 Method Not Allowed`) are also rendered as Problem Details.

---

## Testing

Run the integration and authorization suite:

```powershell
uv run python -m pytest -v
```

The suite covers:

- CRUD flows for users, tickets, and comments, authenticated via `/auth/register`,
  `/auth/token`, or seeded users.
- The full positive/negative AuthZ matrix: unauthenticated `401` with
  `WWW-Authenticate: Bearer`, employee-vs-agent `403` boundaries, ownership scoping,
  agent-only deletion, and agent-only user management.
- Registration role-forcing (`employee`) and verification that `password_hash` is
  stored as an Argon2id hash and never returned.
- Tampered and expired JWTs returning `401`.
- Pagination totals, `status`/`priority` filtering, nested comments, cascade delete,
  `404`/`409`/`422` Problem Details, migration smoke checks, and seed idempotency.
- SLA unit coverage (`tests/test_sla.py`) for the 4/8/24/72 mapping, weekend rollover,
  strict overdue boundary, inactive-status handling, and the four-hour due-soon window.
- SLA API coverage for create/list/detail fields, resolved/closed behaviour, role-scoped
  summary counts, partition invariants, and the migration backfill.

`SECRET_KEY` is set inside `tests/test_api.py` **before** importing `app.main`, and
`get_db` is overridden with a disposable SQLite engine under pytest's `tmp_path`. The
real `tickets.db` is never opened or modified.

---

## Security Scans

Run each check from the project root:

```powershell
# Lint
uv run python -m ruff check .

# Static application security testing
uv run python -m bandit -r app

# Dependency vulnerability audit
uv run python -m pip_audit
```

All three must pass with zero ruff errors and zero open critical/high findings. See
[`THREATS.md`](THREATS.md) for the five-threat model and how each mitigation maps to
code and tests.

---


## AI Triage and Support Assistant

The backend exposes three authenticated AI endpoints:

- `POST /ai/triage` - accepts `{title, description}` and returns structured `{category, priority, suggested_reply, source}`. Emails/phone numbers are masked server-side before provider calls. On provider failure/timeout/malformed output/missing key, it returns a safe manual-triage fallback (`category="general"`, `priority="medium"`, non-empty reply, `source="manual triage"`).
- `POST /ai/chat` - accepts `{messages:[{role:"user"|"assistant", content}]}` and streams plain-text assistant deltas (`text/plain; charset=utf-8`). Client-supplied `system` messages are rejected. PII is masked before provider calls. Provider failures return a readable fallback/interruption notice.
- `POST /ai/assistant` - accepts `{message}` or `{approval:{id, decision, comment?}}`. Runs a bounded model loop over the three server-owned MCP tools `search_tickets`, `get_ticket`, and `add_comment` with the caller's RBAC scope. Ticket text is untrusted and PII-masked. The model can only create a pending approval; a separate explicit approval request creates exactly one caller-authored comment. Returns `{status, answer, pending_approval?, tool_calls[], steps_used}` with `status` in `completed | approval_required | approval_rejected | step_limit | unavailable`. Invalid/expired/replayed/mismatched approvals return `409` Problem Details and never write. See [the trust-boundary guide](../docs/assistant-trust-boundary.md).

Example (PowerShell):

```powershell
$token = (Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/auth/token -Body @{ username = 'grace@example.com'; password = '<seed password>' }).access_token
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/ai/triage -Headers @{ Authorization = "Bearer $token" } -ContentType 'application/json' -Body '{"title":"VPN issue","description":"Cannot connect from home"}'
```

Offline evaluation (requires configured provider access; exits non-zero when unavailable):

```powershell
uv run python -m eval.run_eval
```

## OpenAPI Contract

The live schema is served at `/openapi.json`, with interactive docs at `/docs` and
`/redoc`. If routes or schemas change, re-export the committed contract and update
`SPEC.md` as needed:

```powershell
uv run python -c "import json; from app.main import app; open('openapi.json', 'w').write(json.dumps(app.openapi(), indent=2))"
```

Per the project rules in [`AGENTS.md`](AGENTS.md), keep `SPEC.md`, `openapi.json`, and the
FastAPI routes in sync, and manage all schema changes through Alembic.
