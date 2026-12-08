# Phase 1 Data Model: MCP Ticket Assistant Agent

**Feature**: `003-mcp-ticket-assistant` | **Date**: 2026-12-08

## 1. Overview

The feature adds one persistence table, `assistant_approvals`, and a set of request/response and
MCP tool schemas. Existing `users`, `tickets`, and `comments` tables are unchanged. All schema
changes ship through one Alembic revision; application code never calls `create_all()`.

```text
users 1 ─── * tickets 1 ─── * comments
  │              │              │
  │              │              └── 0..1 assistant_approvals.comment_id
  │              └── * assistant_approvals.ticket_id
  └── * assistant_approvals.user_id
```

An approval is server-owned state. It is not a ticket, comment, or user record, and it cannot grant
permissions beyond the authenticated user's existing access.

## 2. New ORM Entity: `AssistantApproval`

Table name: `assistant_approvals`

| Column | SQLAlchemy type | Constraints | Notes |
| --- | --- | --- | --- |
| `id` | `Integer` | Primary key, autoincrement | Internal identifier |
| `token_hash` | `String(64)` | `NOT NULL`, `UNIQUE`, indexed | Hex SHA-256 of the raw approval token; the raw token is never stored |
| `user_id` | `Integer` | `ForeignKey("users.id", ondelete="CASCADE")`, `NOT NULL`, indexed | Caller who may approve |
| `ticket_id` | `Integer` | `ForeignKey("tickets.id", ondelete="CASCADE")`, `NOT NULL`, indexed | Target ticket |
| `comment_body` | `String(1000)` | `NOT NULL` | Exact proposed text, after trimming |
| `comment_hash` | `String(64)` | `NOT NULL` | Hex SHA-256 of `comment_body` |
| `status` | `String(20)` | `NOT NULL`, default/server default `"pending"`, indexed | `pending` / `used` / `rejected` |
| `created_at` | `DateTime(timezone=True)` | `NOT NULL` | UTC issue time |
| `expires_at` | `DateTime(timezone=True)` | `NOT NULL`, indexed | UTC expiry, default `created_at + 600s` |
| `used_at` | `DateTime(timezone=True)` | Nullable | Set when the approval is consumed |
| `comment_id` | `Integer` | `ForeignKey("comments.id", ondelete="SET NULL")`, nullable, unique | Audit link to the created comment |

Indexes:
- `ix_assistant_approvals_token_hash` (unique)
- `ix_assistant_approvals_user_id`
- `ix_assistant_approvals_ticket_id`
- `ix_assistant_approvals_status`
- `ix_assistant_approvals_expires_at`
- `ix_assistant_approvals_comment_id` (unique; SQLite permits multiple `NULL`s)

Optional ORM relationships (unidirectional, no cascade beyond the database):
`user: User`, `ticket: Ticket`, `comment: Comment | None`.

### 2.1 State transitions

| Event | From | To | Side effects |
| --- | --- | --- | --- |
| `add_comment` in proposal mode (no approval context), valid target/text | — | `pending` | Insert approval row; no comment |
| Approval with matching text, valid owner/ticket/time | `pending` | `used` | Insert exactly one comment; set `used_at`, `comment_id`; update ticket `updated_at` |
| Approval with `decision="reject"` | `pending` | `rejected` | No comment |
| Approval with different comment text | `pending` | `rejected` | No comment; caller must make a new proposal |
| Expiry passes | `pending` | `pending` (invalid by time) | No write; a cleanup job is out of scope |
| Replay after use | `used` | `used` | Rejected; no second comment |
| Ticket or user deleted | any | row deleted | Database `ON DELETE CASCADE`; deleted/inaccessible target is reported as a non-disclosing approval-not-found (no ticket existence disclosure) |

### 2.2 Invariants

1. `token_hash` is unique and is the only lookup key for an approval.
2. `comment_body.strip()` has length 1–1000; whitespace-only text is never persisted.
3. `expires_at > created_at`; the default TTL is 600 seconds.
4. `status ∈ {"pending", "used", "rejected"}`.
5. `used_at` is non-null if and only if `status == "used"`.
6. `comment_id` is non-null only after a successful write; at most one approval may reference a
   given comment.
7. A comment is created only by the atomic `pending -> used` transition; there is no other write
   path.
8. The approval's `user_id` must equal the authenticated caller at issue and consumption time.
9. The approval's `ticket_id` must remain accessible to that user at consumption time.
10. The raw approval token, `token_hash`, and `comment_hash` never appear in logs or API responses
    other than the raw token returned once as `pending_approval.id`.

## 3. API Schemas

All datetimes use the existing `UTCDatetime` annotated type so JSON carries an explicit offset.

### 3.1 `AssistantRequest`

| Field | Type | Bounds | Notes |
| --- | --- | --- | --- |
| `message` | `str` | 0–4000 chars | Natural-language request. Required non-empty when `approval` is absent; ignored when `approval` is present |
| `approval` | `AssistantApprovalDecision \| None` | — | Present only on the explicit second request |

### 3.2 `AssistantApprovalDecision`

| Field | Type | Bounds | Notes |
| --- | --- | --- | --- |
| `id` | `str` | 16–128 chars | Raw approval token returned by the proposal |
| `decision` | `Literal["approve", "reject"]` | — | Defaults to `"approve"` |
| `comment` | `str \| None` | ≤1000 chars | Optional echo/verification text; if provided it must exactly match the stored proposal or the request is rejected as `approval_mismatch` |

Validation: `message` must be non-empty after trimming when `approval` is `None`. With `approval`
present, `message` may be empty because the approval itself is the explicit second action.

### 3.3 `AssistantResponse`

| Field | Type | Notes |
| --- | --- | --- |
| `status` | `AssistantOutcome` | `completed`, `approval_required`, `approval_rejected`, `step_limit`, `unavailable` |
| `answer` | `str` | Readable natural-language answer or bounded/fallback message |
| `pending_approval` | `PendingApprovalInfo \| None` | Present only for `approval_required` |
| `tool_calls` | `list[ToolCallRecord]` | Redacted records for this request |
| `steps_used` | `int` | Number of provider turns consumed, `0` for approval-only requests |

### 3.4 `PendingApprovalInfo`

| Field | Type | Notes |
| --- | --- | --- |
| `id` | `str` | Raw single-use approval token |
| `ticket_id` | `int` | Target ticket |
| `ticket_title` | `str` | Accessible ticket title for user confirmation |
| `comment` | `str` | Exact text that will be posted |
| `expires_at` | `UTCDatetime` | Expiry timestamp |

### 3.5 `ToolCallRecord`

| Field | Type | Notes |
| --- | --- | --- |
| `step` | `int` | 1-based provider turn; `0` is reserved for the server-initiated approval-write execution path (no model turn) |
| `tool` | `str` | MCP tool name |
| `args` | `dict[str, Any]` | Recursively PII-masked, truncated arguments |
| `status` | `Literal["ok", "error", "approval_required", "rejected"]` | Outcome |
| `duration_ms` | `float` | Monotonic elapsed milliseconds, one decimal |

## 4. MCP Tool Schemas

### 4.1 `TicketSummary`

| Field | Type | Notes |
| --- | --- | --- |
| `id` | `int` | Ticket id |
| `title` | `str` | Untrusted data when sent to the model |
| `status` | `TicketStatus` | Existing enum |
| `priority` | `TicketPriority` | Existing enum |
| `category` | `TicketCategory` | Existing enum |
| `updated_at` | `UTCDatetime` | Existing timestamp |

### 4.2 `SearchTicketsResult`

| Field | Type | Notes |
| --- | --- | --- |
| `items` | `list[TicketSummary]` | Scoped matches, ordered by `updated_at` descending |
| `total` | `int` | Total matching tickets before `limit` is applied |

### 4.3 `CommentView`

| Field | Type | Notes |
| --- | --- | --- |
| `id` | `int` | Comment id |
| `author_id` | `int` | Existing author id; no author name/email |
| `body` | `str` | Untrusted data |
| `created_at` | `UTCDatetime` | UTC |

### 4.4 `TicketDetail` (extends `TicketSummary`)

| Field | Type | Notes |
| --- | --- | --- |
| `description` | `str` | Untrusted data |
| `reporter_id` | `int` | Existing owner id |
| `created_at` | `UTCDatetime` | UTC |
| `comments` | `list[CommentView]` | At most the 20 most recent comments, ordered by `created_at` ascending within that window |

### 4.5 `AddCommentResult`

| Field | Type | Notes |
| --- | --- | --- |
| `status` | `Literal["approval_required", "created"]` | Proposal or write result |
| `approval_id` | `str \| None` | Raw token only for `approval_required` |
| `ticket_id` | `int` | Target ticket |
| `ticket_title` | `str` | Accessible title |
| `comment` | `str` | Exact proposed/posted text |
| `comment_id` | `int \| None` | Set only for `created` |
| `expires_at` | `UTCDatetime \| None` | Set only for `approval_required` |

The `add_comment` tool input is only `{ ticket_id, body }`. Approval mode is a server-factory
closure set by the service after it validates the caller's raw token; it is never a model-supplied
argument.

## 5. Validation and Authorization Rules

- **Search query**: trimmed, 1–200 characters; employees are filtered to `reporter_id =
  current_user.id`; agents are unrestricted. Pattern matching is parameterized.
- **Search limit**: 1–25, default 10.
- **Ticket id**: integer > 0.
- **Comment body**: trimmed, 1–1000 characters, matching the existing `Comment.body` column.
  Empty/whitespace-only bodies are rejected before an approval is offered.
- **Approval id**: raw token, 16–128 characters; looked up by SHA-256 hash.
- **Approval ownership**: `user_id` must equal the authenticated caller; a mismatch is reported as
  not found, not as another user's approval.
- **Approval target**: the ticket must still exist and be accessible; otherwise no write.
- **Approval text**: the stored `comment_body` is authoritative. A different supplied text marks
  the approval `rejected` and returns `409 approval_mismatch`.
- **Approval time**: `expires_at > now` is required in the atomic update.
- **Single use**: only `status == "pending"` can transition to `used`; the conditional update's
  rowcount must be exactly 1.
- **Model authority**: no schema accepts `user_id`, `author_id`, `role`, `approved`, or
  `permission` from model/tool arguments.

## 6. Retention and Audit

- Approvals are retained after use/rejection as audit records; this feature does not delete them.
- Expired `pending` rows remain until a future cleanup job or database maintenance removes them.
- Logs contain the redacted `ToolCallRecord`, not raw tokens or the system prompt.
- `comment_id` links a used approval to the exact created comment for incident review.

## 7. Migration Notes

- One Alembic revision, based on the current head `d5b2c3e4f6a7`, creates `assistant_approvals`
  with `render_as_batch=True`.
- The migration adds only a new table and its indexes; no existing column or constraint changes.
- The existing migration smoke test that checks expected table names remains valid because the new
  table is additive.
