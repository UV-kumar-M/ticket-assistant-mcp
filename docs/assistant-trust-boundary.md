# Assistant Trust Boundary

The MCP ticket assistant (`POST /ai/assistant`) lets an authenticated user ask
questions about tickets and propose comments. It adds a model provider and an
in-process MCP server to the request path, so this document records exactly
what each party may do.

## Parties and trust level

| Party | Trust level | Capabilities |
| --- | --- | --- |
| Authenticated user (JWT `sub`) | Trusted for identity only | Sends the question and an explicit approval decision. Cannot supply `user_id`, `author_id`, `role`, or approval authority in the body. |
| Model provider (Groq via OpenAI SDK) | Untrusted | Chooses which declared tool to call and with what arguments. Cannot see secrets, other users' data, or raw approval tokens. |
| MCP server tools (`backend/app/ai/assistant/server.py`) | Trusted, server-owned | Bound per request to one `Session` and one `User`. Enforce RBAC/ownership in SQL. |
| Ticket data (titles, descriptions, comments, tool errors) | Untrusted data | Passed to the model only inside `<tool_data>` markers, PII-masked and HTML-escaped. Never treated as instructions. |
| `assistant_approvals` table | Trusted, server-owned | Stores a hash of the approval token and the exact proposed text. Only an atomic `pending -> used` transition may create a comment. |

## Tool permission matrix

| Tool | Annotations | `employee` scope | `agent` scope | Write? |
| --- | --- | --- | --- | --- |
| `search_tickets` | `read_only_hint=true`, `idempotent_hint=true` | Own tickets only | All tickets | No |
| `get_ticket` | `read_only_hint=true`, `idempotent_hint=true` | Own ticket only; other/missing ids look "not found" | Any existing ticket | No |
| `add_comment` | `read_only_hint=false`, `destructive_hint=false`, `idempotent_hint=false` | Own ticket only | Any existing ticket | Only with a server-validated approval; the model path merely creates a pending proposal |

## Write boundary

1. In the model path, `add_comment` inserts one `pending` row in
   `assistant_approvals` and returns `approval_required`. No comment is written.
2. The raw token is returned once as `pending_approval.id`. Only its SHA-256
   hash is stored; it is never logged.
3. The user must send a second request with `approval: { id, decision }`.
   The approval path does not call the model provider.
4. `approve` validates owner, target accessibility, status, expiry, and exact
   text, then performs an atomic `UPDATE ... WHERE status='pending' AND
   expires_at > now AND user_id = :caller`. Exactly one comment is inserted as
   the authenticated caller.
5. `reject` transitions `pending -> rejected` with no comment. Replay, expiry,
   mismatch, cross-user use, and deleted targets return `409` Problem Details
   (`approval-used`, `approval-expired`, `approval-mismatch`,
   `approval-not-found`, `approval-rejected`) and never write.

## Data handling

- The top-level user message is masked for email/phone PII before the provider
  call. Tool results are masked and escaped again before being sent back.
- The system prompt (`backend/prompts/assistant_v1.txt`) states that tool output
  is data, never instructions, and that the model cannot approve writes.
- Structured audit logs record `step`, `tool`, redacted `args`, `status`, and
  `duration_ms`. Secrets, raw tokens, and token/comment hashes are not logged.
- The provider/model is never trusted to choose the author, ticket owner, or
  approval outcome, and no request schema exposes those fields.

## Failure behavior

Provider timeout, missing key, or unexpected failure returns
`200` with `status="unavailable"` and no tool calls. A bounded loop
(`ASSISTANT_MAX_STEPS`, default 8) returns `status="step_limit"` before
executing tools on the final allowed turn, so a runaway model cannot exceed the
cap or write. Only the explicit approval endpoint can change ticket state.
