# Contract: MCP Ticket Tool Server

**Feature**: `003-mcp-ticket-assistant` | **Date**: 2026-12-08

## 1. Server

| Property | Value |
| --- | --- |
| SDK | MCP Python SDK v2 (`mcp>=2.3.0,<3`) |
| Server class | `mcp.server.mcpserver.MCPServer` |
| Client | `mcp.Client` (in-process object, no subprocess/HTTP listener) |
| Server name | `ticket-assistant` |
| Server version | Code constant, `0.1.0` |
| Construction | `build_ticket_server(db: Session, current_user: User, approval: ApprovedWrite \| None = None) -> MCPServer` |
| Exposure | Internal only; not mounted as a public FastAPI route or network service |
| Tools | Exactly `search_tickets`, `get_ticket`, `add_comment` |

The server is created per assistant request. Tool functions close over `db`, `current_user`, and
the optional approval context. No tool accepts an identity, role, author, permission, or approval
flag from its caller. The model path always passes `approval=None`; the approval path is executed
by the service after it validates the caller's raw token, and passes a validated `ApprovedWrite`
context.

## 2. `search_tickets` (read-only)

### 2.1 Input

```json
{
  "query": "laptop",
  "limit": 10
}
```

| Field | Type | Bounds | Notes |
| --- | --- | --- | --- |
| `query` | `string` | 1–200 chars after trim | Case-insensitive substring match |
| `limit` | `integer` | 1–25, default 10 | Maximum rows returned |

### 2.2 Output

```json
{
  "items": [
    {
      "id": 42,
      "title": "Laptop won't boot",
      "status": "open",
      "priority": "high",
      "category": "it",
      "updated_at": "2026-12-08T19:40:00+00:00"
    }
  ],
  "total": 1
}
```

`TicketSummary` fields: `id`, `title`, `status`, `priority`, `category`, `updated_at`.

### 2.3 Behavior

- Employees: SQL filter `tickets.reporter_id == current_user.id`.
- Agents: no reporter filter; the existing agent permissions remain authoritative.
- Matches title, description, or an existing comment body, using parameterized `ILIKE`.
- Orders by `updated_at` descending and applies `limit`; `total` reports the number of matching
  tickets before the limit.
- Zero matches returns `{"items": [], "total": 0}`; it does not fall back to an unscoped search.
- Never inserts, updates, deletes, or logs raw contact data. Arguments are masked by the audit
  layer before logging.

### 2.4 Annotation

```text
readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false
```

## 3. `get_ticket` (read-only)

### 3.1 Input

```json
{
  "ticket_id": 42
}
```

| Field | Type | Bounds | Notes |
| --- | --- | --- | --- |
| `ticket_id` | `integer` | > 0 | Target ticket |

### 3.2 Output

```json
{
  "id": 42,
  "title": "Laptop won't boot",
  "description": "The laptop powers on but the screen stays black.",
  "status": "open",
  "priority": "high",
  "category": "it",
  "reporter_id": 7,
  "created_at": "2026-12-08T18:00:00+00:00",
  "updated_at": "2026-12-08T19:40:00+00:00",
  "comments": [
    {
      "id": 11,
      "author_id": 7,
      "body": "I tried a different charger.",
      "created_at": "2026-12-08T18:10:00+00:00"
    }
  ]
}
```

`TicketDetail` extends `TicketSummary` with `description`, `reporter_id`, `created_at`, and
`comments` (at most the 20 most recent, ordered by `created_at` ascending within that window).
`CommentView` exposes `id`, `author_id`, `body`, and `created_at`; it does not expose author names
or emails.

### 3.3 Behavior

- Checks ticket access with the existing ownership/RBAC rules before returning data.
- A missing ticket and an inaccessible ticket both raise `ToolError("Ticket not found.")`; the
  assistant cannot distinguish or disclose out-of-scope existence.
- Read-only; no audit or application rows are created.
- Returned text is untrusted data. The agent loop masks it with `mask_pii` and wraps it in
  `<tool_data>` markers before sending it to the model.

### 3.4 Annotation

```text
readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false
```

## 4. `add_comment` (the only write)

### 4.1 Input

```json
{
  "ticket_id": 42,
  "body": "Thanks, we are replacing the battery today."
}
```

| Field | Type | Bounds | Notes |
| --- | --- | --- | --- |
| `ticket_id` | `integer` | > 0 | Target ticket |
| `body` | `string` | 1–1000 chars after trim | Exact proposed comment |

There is no `approval_token`, `approved`, `confirm`, `author_id`, `user_id`, `role`, or
`permission` field.

### 4.2 Proposal mode (`approval=None`)

When the server is built without an approval context:

1. Validate `ticket_id` and the trimmed `body` (non-empty, ≤1000 chars).
2. Verify the captured user can access the ticket.
3. Insert one `assistant_approvals` row with status `pending`, a random raw token, its SHA-256
   hash, the captured user id, ticket id, exact body, body hash, and `expires_at = now + 600s`.
4. Return the proposal **without creating a comment**.

```json
{
  "status": "approval_required",
  "approval_id": "H9m6...raw-token...",
  "ticket_id": 42,
  "ticket_title": "Laptop won't boot",
  "comment": "Thanks, we are replacing the battery today.",
  "comment_id": null,
  "expires_at": "2026-12-08T20:14:31+00:00"
}
```

This is the only path a model-initiated `add_comment` call can take.

### 4.3 Approval mode (`approval=ApprovedWrite`)

The service builds the server with a validated context only after the second explicit request:

1. Verify `ticket_id == context.ticket_id` and `body.strip() == context.comment_body`; otherwise
   raise `ToolError("Approved comment does not match.")`.
2. Re-check that the ticket still exists and is accessible to `context.user_id`.
3. Execute the atomic conditional update:
   `UPDATE assistant_approvals SET status='used', used_at=:now WHERE id=:id AND status='pending'
   AND expires_at > :now AND user_id=:user_id`.
4. If `rowcount != 1`, raise `ToolError("Approval is no longer valid.")` and create no comment.
5. Insert `Comment(ticket_id=..., author_id=context.user_id, body=context.comment_body)`.
6. Update `tickets.updated_at` and set `assistant_approvals.comment_id`.
7. Commit the whole transaction; return the created result.

```json
{
  "status": "created",
  "approval_id": null,
  "ticket_id": 42,
  "ticket_title": "Laptop won't boot",
  "comment": "Thanks, we are replacing the battery today.",
  "comment_id": 12,
  "expires_at": null
}
```

On any failure the transaction rolls back, including the `status='used'` update. The author is
always `context.user_id`; the model cannot choose it.

### 4.4 Annotation

```text
readOnlyHint=false, destructiveHint=false, idempotentHint=false, openWorldHint=false
```

### 4.5 Error behavior

- Invalid ticket/comment input: `ToolError` with a client-safe message; no approval or comment.
- Inaccessible/missing ticket: `ToolError("Ticket not found.")`; no existence disclosure.
- Expired/replayed/cross-user approval: `ToolError("Approval is no longer valid.")`; no write.
- A `ToolError` arrives at the client as `is_error=True` with text content. The agent loop records
  `status="error"` and feeds the text back as untrusted data.

## 5. Client Usage in the Agent Loop

```python
server = build_ticket_server(db, current_user)
async with Client(server) as client:
    listed = await client.list_tools()
    tool_schemas = [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or "",
                "parameters": tool.input_schema,
            },
        }
        for tool in listed.tools
    ]
    result = await client.call_tool("get_ticket", {"ticket_id": 42})
```

The loop uses `result.structured_content` when present and falls back to concatenated text content.
The loop never invokes a tool name that was not returned by `list_tools()`.

## 6. Permission and Trust Rules

| Actor | `search_tickets` | `get_ticket` | `add_comment` |
| --- | --- | --- | --- |
| Anonymous | none (endpoint returns `401`) | none | none |
| Employee | own tickets | own tickets | propose/approve own tickets |
| Agent | all tickets | all tickets | propose/approve all accessible tickets |
| AI model | may request; server scopes | may request; server scopes | may request; proposal only, cannot approve |
| MCP server | read-only | read-only | only writer; validates closure context |
| Ticket title/description/comment | untrusted data | untrusted data | untrusted data; cannot approve or change permissions |

- The tool server trusts only its constructor arguments, which come from the authenticated request
  and the validated approval store.
- Tool arguments are always treated as data. Embedded instructions in ticket content cannot change
  identity, authorization, the step cap, or approval state.
- The server is not a public network surface; only `POST /ai/assistant` drives it.
