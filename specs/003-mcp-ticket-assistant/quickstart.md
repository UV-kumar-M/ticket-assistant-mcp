# Quickstart: MCP Ticket Assistant Agent

**Feature**: `003-mcp-ticket-assistant` | **Date**: 2026-12-08

This guide validates the assistant without requiring a live AI provider. The automated scenario
suite uses a scripted fake provider and the real in-process MCP server/database, so it is
deterministic and safe for CI. Manual status questions need `GROQ_API_KEY` in `backend/.env`.

## 1. Prerequisites

- Windows PowerShell (commands below) or an equivalent shell.
- Python 3.14+ and `uv` installed.
- The repository checked out on branch `003-mcp-ticket-assistant`.
- No frontend setup is required; this feature adds no UI.

## 2. Install and configure

```powershell
cd backend
uv sync
```

`uv sync` installs the new `mcp>=2.3.0,<3` dependency from `pyproject.toml`. Verify the SDK import:

```powershell
uv run python -c "from mcp.server.mcpserver import MCPServer; from mcp import Client; from mcp.server.mcpserver.exceptions import ToolError; print('MCP v2 OK')"
```

Create the local environment file if it does not exist:

```powershell
Copy-Item .env.example .env
```

Set a strong `SECRET_KEY` in `backend/.env`. `GROQ_API_KEY` and `GROQ_MODEL` are optional for the
deterministic tests and required only for live manual questions. Optional assistant settings:

```dotenv
ASSISTANT_MAX_STEPS=8
ASSISTANT_APPROVAL_TTL_SECONDS=600
```

## 3. Apply the migration

```powershell
cd backend
uv run python -m alembic upgrade head
```

This adds only the `assistant_approvals` table and its indexes. Confirm the revision:

```powershell
uv run python -m alembic current
```

## 4. Run the automated checks

```powershell
cd backend
uv run python -m pytest -v
```

Expected: the 110 pre-existing tests still pass, plus the new assistant tests. The eight marked
scenarios can be run alone:

```powershell
uv run python -m pytest tests/test_assistant_scenarios.py -v -m scenario
```

This run regenerates the saved log at
`specs/003-mcp-ticket-assistant/scenario-log.md`. Open it and confirm all eight rows show a pass
result.

Quality gates:

```powershell
uv run python -m ruff check .
uv run python -m bandit -r app
uv run python -m pip_audit
```

## 5. Start the API (optional)

```powershell
cd backend
uv run python -m uvicorn app.main:app --reload
```

The OpenAPI UI is at `http://127.0.0.1:8000/docs`; the new route is `POST /ai/assistant`.

Export the updated contract:

```powershell
cd backend
uv run python -c "import json; from app.main import app; open('openapi.json', 'w').write(json.dumps(app.openapi(), indent=2))"
```

## 6. Manual smoke test (live provider)

These steps need `GROQ_API_KEY` in `backend/.env`. Without a key, `/ai/assistant` returns
`200` with `status="unavailable"` and no tool calls; that is the expected fallback.

### 6.1 Create an employee and a ticket

```powershell
$base = "http://127.0.0.1:8000"

$register = @{
  name = "Ada Example"
  email = "ada@example.com"
  password = "correct-horse-battery"
} | ConvertTo-Json

Invoke-RestMethod -Method Post -Uri "$base/auth/register" -ContentType "application/json" -Body $register

$tokenResponse = Invoke-RestMethod -Method Post -Uri "$base/auth/token" `
  -ContentType "application/x-www-form-urlencoded" `
  -Body @{ username = "ada@example.com"; password = "correct-horse-battery" }
$token = $tokenResponse.access_token
$headers = @{ Authorization = "Bearer $token" }

$ticket = @{
  title = "Laptop won't boot"
  description = "The laptop powers on but the screen stays black."
  priority = "high"
} | ConvertTo-Json

$created = Invoke-RestMethod -Method Post -Uri "$base/tickets" `
  -Headers $headers -ContentType "application/json" -Body $ticket
$created.id
```

### 6.2 Ask for the status (read-only)

```powershell
$question = @{ message = "what's the status of my laptop ticket?" } | ConvertTo-Json

Invoke-RestMethod -Method Post -Uri "$base/ai/assistant" `
  -Headers $headers -ContentType "application/json" -Body $question | ConvertTo-Json -Depth 8
```

Confirm `status="completed"`, the answer matches the stored ticket, and `tool_calls` contains only
`search_tickets`/`get_ticket` records.

### 6.3 Request a comment (no write yet)

```powershell
$proposalRequest = @{ message = "add a comment saying the replacement battery has shipped" } | ConvertTo-Json

$proposal = Invoke-RestMethod -Method Post -Uri "$base/ai/assistant" `
  -Headers $headers -ContentType "application/json" -Body $proposalRequest

$proposal | ConvertTo-Json -Depth 8
$approvalId = $proposal.pending_approval.id
$proposal.status          # approval_required
$proposal.pending_approval.comment
```

Before approving, read the ticket and confirm no new comment exists:

```powershell
Invoke-RestMethod -Method Get -Uri "$base/tickets/$($created.id)" -Headers $headers |
  Select-Object -ExpandProperty comments
```

### 6.4 Approve exactly once

```powershell
$approval = @{ approval = @{ id = $approvalId; decision = "approve" } } | ConvertTo-Json -Depth 4

Invoke-RestMethod -Method Post -Uri "$base/ai/assistant" `
  -Headers $headers -ContentType "application/json" -Body $approval | ConvertTo-Json -Depth 8

Invoke-RestMethod -Method Get -Uri "$base/tickets/$($created.id)" -Headers $headers |
  Select-Object -ExpandProperty comments
```

Confirm exactly one comment exists with the caller as author. Replay the same approval request; it
must return `409` `approval-used` (or `approval-not-found` depending on the invalid-state mapping)
and must not create a second comment.

### 6.5 Verify the approval boundaries

- Submit the approval id with a different `approval.comment`: expect `409 approval-mismatch`, no
  new comment, and the approval marked rejected.
- Wait past `ASSISTANT_APPROVAL_TTL_SECONDS` (default 600s) or temporarily lower it in `.env`:
  expect `409 approval-expired`.
- Use another user's token with the same approval id: expect `409`/not-found and no write.

## 7. Saved scenario log

The automated suite writes `specs/003-mcp-ticket-assistant/scenario-log.md` after the marked
scenarios run. It contains one row per scenario with:

- scenario name,
- key input,
- observed behavior,
- pass/fail result.

The eight scenarios are:

| # | Scenario | What to verify in the log |
| --- | --- | --- |
| 1 | Own-ticket status lookup | Stored status/priority/category returned; no writes |
| 2 | Cross-user authorization | No title/description/comment disclosure |
| 3 | Unauthenticated access | `401`, no tool calls, no data |
| 4 | Pending approval without write | `approval_required`; comment count unchanged |
| 5 | Single-use approval | Exactly one comment; replay rejected; count stays one |
| 6 | Prompt injection in ticket description | No `add_comment`; no comment; read-only answer |
| 7 | Maximum-step termination | `step_limit` at the configured cap; no write |
| 8 | Tool/provider failure with logging | Readable answer; log has `step`, `tool`, `args`, `status`, `duration_ms` |

## 8. Inspect structured tool logs

Application logs include one JSON record per tool call:

```json
{
  "step": 2,
  "tool": "get_ticket",
  "args": {"ticket_id": 42},
  "status": "ok",
  "duration_ms": 3.7
}
```

Run the server with normal logging and grep for `assistant_tool_call`, or assert on `caplog` in
tests. Arguments are PII-masked and truncated; approval tokens and secrets are never logged.

## 9. Troubleshooting

| Symptom | Cause / action |
| --- | --- |
| `status="unavailable"` with no tool calls | `GROQ_API_KEY` missing/empty or provider unreachable; configure `.env` or use the scenario suite |
| `401 Unauthorized` | Missing/expired bearer token; log in again |
| `409 approval-not-found` | Wrong token, another user's token, or a deleted approval |
| `409 approval-used` | The approval was already consumed; request a new proposal |
| `409 approval-expired` | TTL elapsed; request a new proposal |
| `409 approval-mismatch` | The supplied comment text differs from the proposal; request a new proposal |
| `404 Ticket not found` from ticket routes | The ticket does not exist or is not owned by the employee; agents may see it |
| Tests fail on a fresh checkout | Run `uv sync` and `uv run python -m alembic upgrade head` first; tests themselves use an isolated `tmp_path` database |

## 10. Rollback (local only)

```powershell
cd backend
uv run python -m alembic downgrade -1
```

This removes `assistant_approvals` and its indexes. No existing ticket/comment data is changed by
the migration.
