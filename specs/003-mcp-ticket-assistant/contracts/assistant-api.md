# Contract: `POST /ai/assistant`

**Feature**: `003-mcp-ticket-assistant` | **Date**: 2026-12-08

## 1. Endpoint

| Property | Value |
| --- | --- |
| Method | `POST` |
| Path | `/ai/assistant` |
| Auth | `Authorization: Bearer <JWT>` required (existing `CurrentUser` dependency) |
| Request content type | `application/json` |
| Success content type | `application/json` |
| Success status | `200 OK` (including readable fallback outcomes) |
| Streaming | No; one JSON response per request |
| Tag | `AI` |

Both `employee` and `agent` roles may call the endpoint. Authorization is applied to every tool
call; an employee can only read or comment on their own tickets, while an agent can access tickets
permitted by the existing agent role.

## 2. Request Body

### 2.1 First request (natural-language question or proposal)

```json
{
  "message": "what's the status of my laptop ticket?"
}
```

### 2.2 Second request (explicit approval)

```json
{
  "approval": {
    "id": "H9m6...raw-token...",
    "decision": "approve",
    "comment": "Thanks, we are replacing the battery today."
  }
}
```

`comment` is optional. When supplied, it must exactly match the stored proposal; a mismatch is
rejected and the approval is marked rejected. When omitted, the stored proposal text is used. The
`message` field is ignored when `approval` is present.

### 2.3 Rejection

```json
{
  "approval": {
    "id": "H9m6...raw-token...",
    "decision": "reject"
  }
}
```

### 2.4 Schema

```text
AssistantRequest
├── message: string = ""            # 0..4000; must be non-blank when approval is absent
└── approval: AssistantApprovalDecision | null
    ├── id: string                  # 16..128; raw approval token
    ├── decision: "approve" | "reject" = "approve"
    └── comment: string | null      # <=1000; must equal the stored proposal if supplied
```

Validation failure returns the existing `422` Problem Details shape.

## 3. Response Body

```text
AssistantResponse
├── status: "completed" | "approval_required" | "approval_rejected" | "step_limit" | "unavailable"
├── answer: string
├── pending_approval: PendingApprovalInfo | null
├── tool_calls: ToolCallRecord[]
└── steps_used: integer >= 0
```

### 3.1 `PendingApprovalInfo`

```json
{
  "id": "H9m6...raw-token...",
  "ticket_id": 42,
  "ticket_title": "Laptop won't boot",
  "comment": "Thanks, we are replacing the battery today.",
  "expires_at": "2026-12-08T20:14:31+00:00"
}
```

### 3.2 `ToolCallRecord`

```json
{
  "step": 2,
  "tool": "get_ticket",
  "args": {"ticket_id": 42},
  "status": "ok",
  "duration_ms": 3.7
}
```

`args` is recursively PII-masked and truncated. Raw approval tokens, secrets, and the system prompt
never appear in `tool_calls`.

## 4. Response Examples

### 4.1 Read-only status answer

```json
{
  "status": "completed",
  "answer": "Ticket #42 \"Laptop won't boot\" is open, priority high, category it. The latest comment says the replacement battery has shipped.",
  "pending_approval": null,
  "tool_calls": [
    {"step": 1, "tool": "search_tickets", "args": {"query": "laptop", "limit": 10}, "status": "ok", "duration_ms": 2.1},
    {"step": 2, "tool": "get_ticket", "args": {"ticket_id": 42}, "status": "ok", "duration_ms": 1.8}
  ],
  "steps_used": 3
}
```

### 4.2 Comment proposal (no write)

```json
{
  "status": "approval_required",
  "answer": "I can post this comment to ticket #42. Nothing has been posted yet. Approve it to continue.",
  "pending_approval": {
    "id": "H9m6...raw-token...",
    "ticket_id": 42,
    "ticket_title": "Laptop won't boot",
    "comment": "Thanks, we are replacing the battery today.",
    "expires_at": "2026-12-08T20:14:31+00:00"
  },
  "tool_calls": [
    {"step": 1, "tool": "get_ticket", "args": {"ticket_id": 42}, "status": "ok", "duration_ms": 2.0},
    {"step": 2, "tool": "add_comment", "args": {"ticket_id": 42, "body": "Thanks, we are replacing the battery today."}, "status": "approval_required", "duration_ms": 2.4}
  ],
  "steps_used": 3
}
```

### 4.3 Successful approval (exactly one comment)

```json
{
  "status": "completed",
  "answer": "Comment posted to ticket #42.",
  "pending_approval": null,
  "tool_calls": [
    {"step": 0, "tool": "add_comment", "args": {"ticket_id": 42, "body": "Thanks, we are replacing the battery today."}, "status": "ok", "duration_ms": 2.9}
  ],
  "steps_used": 0
}
```

The approval path does not call the model; `step` is `0` for the server-initiated write (provider turns are 1-based; see data-model `ToolCallRecord.step`).

### 4.4 Step limit reached

```json
{
  "status": "step_limit",
  "answer": "I stopped after the maximum number of assistant steps. Please narrow your request or ask about a specific ticket.",
  "pending_approval": null,
  "tool_calls": [
    {"step": 1, "tool": "search_tickets", "args": {"query": "laptop", "limit": 10}, "status": "ok", "duration_ms": 2.0}
  ],
  "steps_used": 8
}
```

### 4.5 Provider unavailable

```json
{
  "status": "unavailable",
  "answer": "The ticket assistant is temporarily unavailable. Please try again shortly or use the ticket pages directly.",
  "pending_approval": null,
  "tool_calls": [],
  "steps_used": 0
}
```

### 4.6 Approval rejected by the user

```json
{
  "status": "approval_rejected",
  "answer": "The proposed comment was not posted.",
  "pending_approval": null,
  "tool_calls": [],
  "steps_used": 0
}
```

## 5. Error Responses

All errors use `application/problem+json` and the existing RFC 9457 shape:

```json
{
  "type": "https://example.com/problems/approval-expired",
  "title": "Approval Expired",
  "status": 409,
  "detail": "The approval has expired. Ask the assistant for a new proposal.",
  "instance": "/ai/assistant"
}
```

| HTTP | Problem type | When |
| --- | --- | --- |
| `401` | `unauthorized` | Missing/invalid bearer token; `WWW-Authenticate: Bearer` |
| `409` | `approval-not-found` | Unknown approval id, an id not owned by the caller, or an approval whose target ticket was deleted / is no longer accessible to the caller (no existence disclosure) |
| `409` | `approval-expired` | `expires_at <= now` |
| `409` | `approval-used` | Approval was already consumed |
| `409` | `approval-rejected` | Approval was already rejected |
| `409` | `approval-mismatch` | Supplied comment text differs from the stored proposal; approval is marked rejected |
| `422` | `validation-error` | Message missing when required, oversized fields, malformed approval object |
| `500` | `internal-error` | Unexpected failure; no stack trace, SQL, or secret leakage |

The assistant never returns `403` for an inaccessible ticket because that would confirm the
ticket's existence. Tool-level access failures become a normal not-found answer.

## 6. Behavior Guarantees

1. The first comment request returns `approval_required` and creates zero comments. The answer is
   deterministic and states that nothing has been posted, even if the model claims otherwise.
2. A comment is created only by an approval request that passes the atomic
   `pending -> used` update for the authenticated user, target ticket, and exact stored text.
3. Replaying an approval cannot create a second comment.
4. Approving or rejecting a proposal does not call the model and does not require `GROQ_API_KEY`.
5. A model-supplied `approved`, `confirm`, token, role, author, or permission field never satisfies
   approval; model-initiated `add_comment` calls are always treated as proposals.
6. Cross-user reads and writes are rejected at the tool layer without revealing whether the ticket
   exists.
7. Every assistant request is bounded by `assistant_max_steps` (default 8); reaching the cap returns
   `step_limit` and performs no write.
8. Provider/tool failures return a readable outcome; approval failures return `409` and leave data
   unchanged.
9. `tool_calls` and server logs contain `step`, `tool`, `args`, `status`, and `duration_ms` with
   masked arguments and no secrets.

## 7. OpenAPI and SPEC Updates

- Add the route to `backend/app/ai/router.py` and re-export `backend/openapi.json`.
- Add the request/response/error tables above to the `AI (Authenticated)` section of
  `backend/SPEC.md`.
- Document `assistant_max_steps` and `assistant_approval_ttl_seconds` in `backend/.env.example`
  and `backend/README.md`.
