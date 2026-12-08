# SPEC.md — Secure Ticket API (Day 12)

## 1. Purpose
Provide a persistent, authenticated, role-based REST API for creating and managing support tickets, tracking reporters, and posting threaded comments. The service enforces Argon2id password hashing, stateless HS256 JWT bearer authentication, `employee`/`agent` role-based access control (RBAC), pagination, server-side filtering, and RFC 7807/9457 Problem Details error responses.

## 2. Database Schema (SQLAlchemy 2.0 + Alembic)

### 2.1 `users`
| Column | Type | Constraints | Notes |
| --- | --- | --- | --- |
| `id` | `Integer` | Primary Key | Auto-increment |
| `name` | `String(100)` | `NOT NULL` | Min length 2 |
| `email` | `String(255)` | `UNIQUE`, `NOT NULL`, Indexed | Normalized to lowercase |
| `password_hash` | `String(200)` | `NOT NULL` | Argon2id hash (`pwdlib`), never returned in API |
| `role` | `String(20)` | `NOT NULL`, default `"employee"` | `employee \| agent` |
| `created_at` | `DateTime(timezone=True)` | `NOT NULL` | UTC timestamp |

### 2.2 `tickets`
| Column | Type | Constraints | Notes |
| --- | --- | --- | --- |
| `id` | `Integer` | Primary Key | Auto-increment |
| `title` | `String(120)` | `NOT NULL` | Min length 3 |
| `description` | `String(2000)` | `NOT NULL` | Min length 1 |
| `status` | `String(20)` | `NOT NULL`, Indexed, default `"open"` | `open \| in_progress \| resolved \| closed` |
| `priority` | `String(20)` | `NOT NULL`, Indexed, default `"medium"` | `low \| medium \| high \| critical` |
| `category` | `String(20)` | `NOT NULL`, default `"general"` | `general \| it \| access \| billing \| hr \| facilities` |
| `suggested_reply` | `String(2000)` | nullable | Final (possibly edited) AI draft reply; null when unused |
| `ai_category` | `String(20)` | nullable | AI-suggested category snapshot (`general` allowed for manual-triage fallback) |
| `ai_priority` | `String(20)` | nullable | AI-suggested priority snapshot |
| `final_category` | `String(20)` | nullable | Persisted final category when AI audit metadata exists |
| `final_priority` | `String(20)` | nullable | Persisted final priority when AI audit metadata exists |
| `overridden` | `Boolean` | nullable | `true` when AI category/priority differed from final; `false` when AI used and unchanged; `null` when no AI audit |
| `triage_source` | `String(30)` | nullable | `ai \| manual triage`; null when no AI audit |
| `reporter_id` | `Integer` | `FK -> users.id`, `NOT NULL`, Indexed | Derived from JWT `current_user.id` |
| `created_at` | `DateTime(timezone=True)` | `NOT NULL` | UTC timestamp |
| `sla_due_at` | `DateTime(timezone=True)` | `NOT NULL` | Calculated once at creation from `created_at` + `priority` using weekday-only business hours; never recalculated on update |
| `updated_at` | `DateTime(timezone=True)` | `NOT NULL` | Updated on `PATCH` |

### 2.3 `comments`
| Column | Type | Constraints | Notes |
| --- | --- | --- | --- |
| `id` | `Integer` | Primary Key | Auto-increment |
| `ticket_id` | `Integer` | `FK -> tickets.id (ON DELETE CASCADE)`, `NOT NULL`, Indexed | Parent ticket |
| `author_id` | `Integer` | `FK -> users.id`, `NOT NULL` | Derived from JWT `current_user.id` |
| `body` | `String(1000)` | `NOT NULL` | Min length 1 |
| `created_at` | `DateTime(timezone=True)` | `NOT NULL` | UTC timestamp |

### 2.4 `assistant_approvals`
| Column | Type | Constraints | Notes |
| --- | --- | --- | --- |
| `id` | `Integer` | Primary Key | Auto-increment |
| `token_hash` | `String(64)` | `UNIQUE`, `NOT NULL`, Indexed | Hex SHA-256 of the raw single-use approval token; raw token is never stored |
| `user_id` | `Integer` | `FK -> users.id (ON DELETE CASCADE)`, `NOT NULL`, Indexed | Caller who may approve |
| `ticket_id` | `Integer` | `FK -> tickets.id (ON DELETE CASCADE)`, `NOT NULL`, Indexed | Target ticket |
| `comment_body` | `String(1000)` | `NOT NULL` | Exact proposed comment text, trimmed |
| `comment_hash` | `String(64)` | `NOT NULL` | Hex SHA-256 of `comment_body` |
| `status` | `String(20)` | `NOT NULL`, Indexed, default/server default `"pending"` | `pending \| used \| rejected` |
| `created_at` | `DateTime(timezone=True)` | `NOT NULL` | UTC issue time |
| `expires_at` | `DateTime(timezone=True)` | `NOT NULL`, Indexed | UTC expiry (`created_at + ASSISTANT_APPROVAL_TTL_SECONDS`) |
| `used_at` | `DateTime(timezone=True)` | nullable | Set only when consumed |
| `comment_id` | `Integer` | `FK -> comments.id (ON DELETE SET NULL)`, nullable, UNIQUE, Indexed | Audit link to the one created comment |

## 3. Authentication & JWT Contract
- **Password Hashing:** `pwdlib.PasswordHash.recommended()` (Argon2id with per-password random salt). Plaintext passwords are never stored, logged, or returned.
- **Token Signing:** `PyJWT` (`HS256`) using `SECRET_KEY` loaded from `.env` / environment variables via `pydantic-settings` (`SecretStr`).
- **Token Claims:** `sub` (stringified `user.id`), `role` (`employee | agent`), `iat` (UTC epoch), `exp` (UTC epoch, default `iat + 30 min`).
- **Anti-Enumeration Login Errors:** `POST /auth/token` returns `401 Unauthorized` with `WWW-Authenticate: Bearer` and a generic detail (`"Incorrect email or password."`) regardless of whether the email exists or the password is wrong.

## 4. Authorization Matrix (RBAC)
| Endpoint | Unauthenticated | `employee` (own ticket) | `employee` (other's ticket) | `agent` |
| --- | --- | --- | --- | --- |
| `GET /health` | `200` | `200` | `200` | `200` |
| `POST /auth/register` | `201` (forces `employee`) | `201` | `201` | `201` |
| `POST /auth/token` | `200` / `401` | `200` / `401` | `200` / `401` | `200` / `401` |
| `GET /auth/me` | `401` | `200` | `200` | `200` |
| `POST /users` | `401` | `403` | `403` | `201` |
| `GET /users` | `401` | `403` | `403` | `200` |
| `POST /tickets` | `401` | `201` (`403` if `status` is not `open`) | `201` (`403` if `status` is not `open`) | `201` (any initial `status`) |
| `GET /tickets` | `401` | `200` (own only) | `200` (own only) | `200` (all) |
| `GET /tickets/sla-summary` | `401` | `200` (own scope) | `200` (own scope) | `200` (all) |
| `GET /tickets/{id}` | `401` | `200` | `403` | `200` |
| `PATCH /tickets/{id}` | `401` | `200` (`403` if `status` changed) | `403` | `200` |
| `DELETE /tickets/{id}` | `401` | `403` | `403` | `204` |
| `POST /tickets/{id}/comments` | `401` | `201` | `403` | `201` |
| `GET /tickets/{id}/comments` | `401` | `200` | `403` | `200` |
| `POST /ai/assistant` | `401` | `200` (tools scoped to own tickets; approvals for own proposals only) | `200` (tools scoped to own tickets) | `200` (all tickets) |

## 5. API Endpoints

### Health & Auth
- `GET /health` → `200 OK` `{ "status": "ok" }`
- `POST /auth/register` → `201 Created`: Body `{ name, email, password }` (`password` 8–128 chars). Forces `role = "employee"`. Returns `UserResponse`. `409 Conflict` on duplicate email; `422` on invalid input.
- `POST /auth/token` → `200 OK`: Form (`OAuth2PasswordRequestForm`): `username` (email), `password`. Returns `{ access_token, token_type: "bearer" }`.
- `GET /auth/me` → `200 OK`: Returns `UserResponse` for authenticated user.

### Users (Agent-Only)
- `POST /users` → `201 Created`: Body `{ name, email, password, role? }`.
- `GET /users` → `200 OK`: Query `limit` (1–100, default 10), `offset` (>= 0, default 0).

### Tickets (Authenticated; Role & Ownership Scoped)
- `POST /tickets` -> `201 Created`: Body `{ title, description, priority?, status?, category?, suggested_reply?, ai_category?, ai_priority?, triage_source? }`. `reporter_id` derived from JWT `current_user.id`. `status` defaults to `open`; employees may only create tickets with status `open` (any other initial status returns `403`), while agents may set any initial status. `category` defaults to `general`. `suggested_reply` is optional final (possibly edited) reply text. When AI audit fields are supplied, the server derives/persists `final_category`, `final_priority`, `overridden` (category/priority comparison only), and infers `triage_source` as `ai` when omitted; `final_*`/`overridden` are never client-settable. Sets `sla_due_at` once from `created_at` + `priority`.
- `GET /tickets` -> `200 OK`: Query `status?`, `priority?`, `limit` (1-100, default 10), `offset` (>= 0, default 0). `total` reflects role-scoped, filtered count before slicing. Each item includes `category`, `suggested_reply`, `sla_due_at`, `is_overdue`, and `sla_state`.
- `GET /tickets/sla-summary` -> `200 OK`: Returns `{ total, overdue, due_soon, on_track }` for the caller's scope. Employees see only their own tickets; agents see all. Invariant: `total == overdue + due_soon + on_track`.
- `GET /tickets/{ticket_id}` -> `200 OK`: Returns `TicketDetailResponse` (`reporter` + `comments` ordered by `created_at` asc) including `category`, `suggested_reply`, `sla_due_at`, `is_overdue`, and `sla_state`.
- `PATCH /tickets/{ticket_id}` -> `200 OK`: Partial update (`title`, `description`, `status`, `priority`, `category`, `suggested_reply` via `exclude_unset=True`); refreshes `updated_at`. Does not rewrite creation-time AI audit fields.
- `DELETE /tickets/{ticket_id}` -> `204 No Content`: Deletes ticket and cascades comments.

### AI (Authenticated)
- `POST /ai/triage` -> `200 OK`: Body `{ title, description }` (same bounds as ticket title/description). Requires authenticated user (`employee` or `agent`). Masks emails/phones before any provider call. Returns `{ category, priority, suggested_reply, source }` where `source` is `"ai"` or `"manual triage"`. On provider timeout/malformed output/missing key/transient failure, returns the safe fallback: `category="general"`, `priority="medium"`, non-empty `suggested_reply`, `source="manual triage"` (never a 5xx for provider failure).
- `POST /ai/chat` -> `200 OK`: Body `{ messages: [{ role: "user"|"assistant", content }] }` (1..20 messages; client `system` role rejected with `422`). Requires authenticated user. Masks every message before provider access, prepends server-controlled system prompt, and streams plain-text assistant deltas as `text/plain; charset=utf-8` (`Cache-Control: no-cache`, `Connection: keep-alive`, `X-Accel-Buffering: no`). On missing provider/pre-stream failure returns a readable unavailable message; on mid-stream failure appends an interruption notice and closes normally. Auth/validation failures use RFC 9457 Problem Details.
- `POST /ai/assistant` -> `200 OK`: Body `{ message }` or `{ approval: { id, decision: "approve"|"reject", comment? } }`. Requires authenticated user. Runs at most `ASSISTANT_MAX_STEPS` (default `8`) model turns over exactly `search_tickets`, `get_ticket`, and `add_comment`; employees see only their own tickets, agents see all. Returns `{ status, answer, pending_approval?, tool_calls[], steps_used }` where `status` is `completed | approval_required | approval_rejected | step_limit | unavailable`. Ticket/tool text is untrusted, PII-masked, and sent back inside escaped `<tool_data>` markers. Model-path `add_comment` only creates a single-use pending approval (raw token returned once as `pending_approval.id`; only its SHA-256 is stored). The separate approval path does not call the provider and creates exactly one caller-authored comment via an atomic `pending -> used` transition. Invalid, expired, replayed, rejected, mismatched, cross-user, or deleted-target approvals return `409` Problem Details (`approval-not-found`, `approval-expired`, `approval-used`, `approval-rejected`, `approval-mismatch`) and never write. Provider failure returns `status="unavailable"` with a readable answer (not a 5xx).

### Comments (Authenticated; Role & Ownership Scoped)
- `POST /tickets/{ticket_id}/comments` → `201 Created`: Body `{ body }`. `author_id` derived from JWT `current_user.id`.
- `GET /tickets/{ticket_id}/comments` → `200 OK`: Query `limit`, `offset`. Ordered by `created_at` asc.

## 6. Error Format (RFC 7807 / 9457)
All `401`, `403`, `404`, `409`, `422`, and `500` error responses return `Content-Type: application/problem+json` (and `401` responses include `WWW-Authenticate: Bearer`):
```json
{
  "type": "https://example.com/problems/forbidden",
  "title": "Forbidden",
  "status": 403,
  "detail": "Not authorized to access another user's ticket.",
  "instance": "/tickets/2"
}
```
Validation errors (`422`) include an `"errors"` array (`[{ "field", "message", "type" }]`). Unhandled `500` errors return a generic Problem Details body without stack traces.

## 7. Acceptance Criteria
1. `uv run python -m alembic upgrade head` applies cleanly on an empty SQLite database.
2. `uv run python -m app.seed` idempotently seeds Argon2id-hashed synthetic `employee` and `agent` users, tickets, and comments.
3. `openapi.json` matches the live FastAPI routes and schemas.
4. `uv run python -m pytest -v` passes all CRUD, pagination, filter, Problem Details, SLA calculation/summary, and positive/negative AuthZ matrix tests (`401`/`403`/`200`/`201`/`204`) against an isolated `tmp_path` test DB.
5. `uv run python -m ruff check .`, `uv run python -m bandit -r app`, and `uv run python -m pip_audit` pass with zero errors and zero open critical/high findings.
6. `THREATS.md` documents 5 concrete security threats and their implemented mitigations.
7. The Alembic migration adds `tickets.sla_due_at` as non-null and backfills existing rows from `created_at` + `priority` with the same weekday-only rule used at runtime.
8. `POST /ai/assistant` uses only the three MCP tools, bounds provider turns, keeps ticket/tool text untrusted and PII-masked, and writes comments only through a server-owned single-use approval; the eight marked scenarios regenerate `specs/003-mcp-ticket-assistant/scenario-log.md` with all pass results.