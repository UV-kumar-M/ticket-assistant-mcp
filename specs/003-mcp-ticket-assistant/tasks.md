# Tasks: MCP Ticket Assistant Agent

**Input**: Design documents from `/specs/003-mcp-ticket-assistant/`
**Prerequisites**: plan.md (required), spec.md (required for user stories), research.md, data-model.md, contracts/

**Tests**: Included — the feature spec explicitly requires automated coverage (FR-030–FR-035) including an 8-scenario deterministic suite and a saved scenario log.

**Organization**: Tasks are grouped by user story to enable independent implementation and testing of each story.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (e.g., US1, US2, US3)
- Include exact file paths in descriptions

## Path Conventions

- **Web app**: `backend/app/`, `backend/tests/`, `backend/prompts/`, `backend/alembic/versions/`, `docs/`, `specs/003-mcp-ticket-assistant/`
- Backend-only feature; `frontend/` is unchanged.

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Add dependencies, configuration, prompt asset, and package scaffold for the assistant.

- [X] T001 Add `mcp>=2.3.0,<3` dependency in `backend/pyproject.toml` and run `uv sync` to update `backend/uv.lock`
- [X] T002 [P] Add `assistant_max_steps` and `assistant_approval_ttl_seconds` settings in `backend/app/config.py` and document optional entries in `backend/.env.example` (per data-model.md migration/config notes; defaults 8 and 600)
- [X] T003 [P] Add `ASSISTANT_PROMPT_VERSION = "assistant_v1"` in `backend/app/ai/prompt.py` and create trusted prompt `backend/prompts/assistant_v1.txt` with untrusted-ticket-content and no-LLM-approval rules
- [X] T004 [P] Create assistant package scaffold `backend/app/ai/assistant/__init__.py`

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Core data, schemas, error handling, audit, approval store, and MCP server wiring that MUST be complete before user story work.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete.

- [X] T005 Add `AssistantApproval` ORM model and relationships in `backend/app/models.py` (per data-model.md: `AssistantApproval.id`, `AssistantApproval.token_hash`, `AssistantApproval.user_id`, `AssistantApproval.ticket_id`, `AssistantApproval.comment_body`, `AssistantApproval.comment_hash`, `AssistantApproval.status`, `AssistantApproval.created_at`, `AssistantApproval.expires_at`, `AssistantApproval.used_at`, `AssistantApproval.comment_id`)
- [X] T006 Create Alembic revision adding `assistant_approvals` table/indexes in `backend/alembic/versions/<rev>_add_assistant_approvals.py` (per data-model.md: `AssistantApproval.token_hash`, `AssistantApproval.user_id`, `AssistantApproval.ticket_id`, `AssistantApproval.comment_body`, `AssistantApproval.comment_hash`, `AssistantApproval.status`, `AssistantApproval.created_at`, `AssistantApproval.expires_at`, `AssistantApproval.used_at`, `AssistantApproval.comment_id`; `render_as_batch=True`, no app `create_all()`)
- [X] T007 [P] Add assistant request/response/tool schemas in `backend/app/schemas.py` (per data-model.md: `AssistantRequest.message`, `AssistantApprovalDecision.id`, `AssistantApprovalDecision.decision`, `AssistantApprovalDecision.comment`, `AssistantResponse.status`, `AssistantResponse.answer`, `AssistantResponse.pending_approval`, `AssistantResponse.tool_calls`, `AssistantResponse.steps_used`, `PendingApprovalInfo.id`, `PendingApprovalInfo.ticket_id`, `PendingApprovalInfo.ticket_title`, `PendingApprovalInfo.comment`, `PendingApprovalInfo.expires_at`, `ToolCallRecord.step`, `ToolCallRecord.tool`, `ToolCallRecord.args`, `ToolCallRecord.status`, `ToolCallRecord.duration_ms`, `TicketSummary.id`, `TicketSummary.title`, `TicketSummary.status`, `TicketSummary.priority`, `TicketSummary.category`, `TicketSummary.updated_at`, `TicketDetail.description`, `TicketDetail.reporter_id`, `TicketDetail.created_at`, `TicketDetail.comments`, `CommentView.id`, `CommentView.author_id`, `CommentView.body`, `CommentView.created_at`, `SearchTicketsResult.items`, `SearchTicketsResult.total`, `AddCommentResult.status`, `AddCommentResult.approval_id`, `AddCommentResult.ticket_id`, `AddCommentResult.ticket_title`, `AddCommentResult.comment`, `AddCommentResult.comment_id`, `AddCommentResult.expires_at`)
- [X] T008 [P] Add `ApprovalError` domain error and RFC 9457 409 handler in `backend/app/exceptions.py` and register it in `backend/app/main.py`
- [X] T009 [P] Implement structured tool-call audit record/logging helpers in `backend/app/ai/assistant/audit.py` (per data-model.md: `ToolCallRecord.step`, `ToolCallRecord.tool`, `ToolCallRecord.args`, `ToolCallRecord.status`, `ToolCallRecord.duration_ms`; mask args with existing PII mask, monotonic duration, JSON log; `step` is 1-based for provider turns and `0` for server-initiated approval-write execution)
- [X] T010 Implement approval issue/validate/consume store logic in `backend/app/ai/assistant/approvals.py` (per data-model.md: `AssistantApproval.token_hash`, `AssistantApproval.user_id`, `AssistantApproval.ticket_id`, `AssistantApproval.comment_body`, `AssistantApproval.comment_hash`, `AssistantApproval.status`, `AssistantApproval.created_at`, `AssistantApproval.expires_at`, `AssistantApproval.used_at`, `AssistantApproval.comment_id`; atomic single-use pending->used transition, exact text/user/ticket binding)
- [X] T011 Implement MCP server factory and read-only `search_tickets`/`get_ticket` tools in `backend/app/ai/assistant/server.py` using `MCPServer`/`Client`-compatible v2 patterns (per data-model.md: `TicketSummary.id`, `TicketSummary.title`, `TicketSummary.status`, `TicketSummary.priority`, `TicketSummary.category`, `TicketSummary.updated_at`, `TicketDetail.description`, `TicketDetail.reporter_id`, `TicketDetail.created_at`, `TicketDetail.comments`, `CommentView.id`, `CommentView.author_id`, `CommentView.body`, `CommentView.created_at`, `SearchTicketsResult.items`, `SearchTicketsResult.total`; identity bound via server closure, no model-supplied identity args)
- [X] T012 Add isolated pytest fixtures and scripted fake AI provider/client seam in `backend/tests/conftest.py` (tmp_path SQLite, auth helpers, fake provider factory hook for `app.ai.assistant.agent.get_ai_client`)

**Checkpoint**: Foundation ready — model/migration/schemas/approval/audit/server scaffolding exist and tests can run against an isolated DB.

---

## Phase 3: User Story 1 - Ask the assistant for a ticket's status (Priority: P1) 🎯 MVP

**Goal**: An authenticated user can ask a natural-language status question; the assistant uses read-only MCP tools to answer from permitted ticket data with no writes.

**Independent Test**: Create a ticket owned by the caller, call `POST /ai/assistant` with a status question, and confirm the answer reflects stored status/priority/category while ticket/comment counts remain unchanged.

### Tests for User Story 1

- [X] T013 [P] [US1] Add integration tests for own-ticket status lookup, ambiguous multiple-match clarification/listing (no arbitrary selection), no-match not-found response, and cross-user no-disclosure in `backend/tests/test_assistant.py`
- [X] T014 [P] [US1] Add integration test for unauthenticated `POST /ai/assistant` returning 401 in `backend/tests/test_assistant.py`

### Implementation for User Story 1

- [X] T015 [US1] Implement bounded read-capable agent loop in `backend/app/ai/assistant/agent.py` (discover MCP tools, map to OpenAI tool schemas, execute tool calls, mask tool results, stop on final answer; uses `assistant_max_steps` config)
- [X] T016 [US1] Implement assistant service orchestration for question flow in `backend/app/ai/assistant/service.py` (build per-request server with captured `CurrentUser`/DB session, handle missing provider config/unavailable path, return `AssistantResponse` per data-model.md: `AssistantResponse.status`, `AssistantResponse.answer`, `AssistantResponse.pending_approval`, `AssistantResponse.tool_calls`, `AssistantResponse.steps_used`)
- [X] T017 [US1] Add authenticated `POST /ai/assistant` route in `backend/app/ai/router.py` wired to the assistant service and schemas (per contracts/assistant-api.md)
- [X] T018 [US1] Ensure read-only tool behavior enforces caller scope and no-existence disclosure for inaccessible tickets in `backend/app/ai/assistant/server.py` (per data-model.md: `SearchTicketsResult.items`, `SearchTicketsResult.total`, `TicketDetail.comments`)

**Checkpoint**: User Story 1 is functional — status questions work for permitted tickets and do not leak cross-user data or mutate state.

---

## Phase 4: User Story 2 - Approve a comment before it is posted (Priority: P1)

**Goal**: A comment request produces a pending approval with no write; only an explicit second approval request creates exactly one comment as the authenticated caller.

**Independent Test**: Ask to comment, verify `approval_required` and no new comment; approve, verify one comment created by caller; replay/mismatch/cross-user/expired approval attempts create no additional comments.

### Tests for User Story 2

- [X] T019 [P] [US2] Add integration tests for pending-approval response, successful single-use approval, replay rejection, concurrent/double-submit same-approval resulting in exactly one comment, and comment-text mismatch rejection in `backend/tests/test_assistant.py`
- [X] T020 [P] [US2] Add integration tests for cross-user approval rejection, expired approval rejection, and deleted/inaccessible-ticket approval failure mapped to non-disclosing `approval-not-found` with no partial write in `backend/tests/test_assistant.py`

### Implementation for User Story 2

- [X] T021 [US2] Implement `add_comment` proposal mode (no approval context) in `backend/app/ai/assistant/server.py` (per data-model.md: `AddCommentResult.status`, `AddCommentResult.approval_id`, `AddCommentResult.ticket_id`, `AddCommentResult.ticket_title`, `AddCommentResult.comment`, `AddCommentResult.comment_id`, `AddCommentResult.expires_at`; validates body and ticket access; creates pending approval only)
- [X] T022 [US2] Implement `add_comment` approved-write mode and service-side approval execution path in `backend/app/ai/assistant/service.py` and `backend/app/ai/assistant/server.py` (per data-model.md: `AssistantApproval.user_id`, `AssistantApproval.ticket_id`, `AssistantApproval.comment_body`, `AssistantApproval.status`, `AssistantApproval.used_at`, `AssistantApproval.comment_id`; atomic consume, exact one comment authored by caller, no model-supplied approval authority)
- [X] T023 [US2] Handle approval decision requests (`approve`/`reject`), mismatch rejection, and deterministic approval-required answer in `backend/app/ai/router.py` and `backend/app/ai/assistant/service.py` (per data-model.md: `AssistantApprovalDecision.id`, `AssistantApprovalDecision.decision`, `AssistantApprovalDecision.comment`, `PendingApprovalInfo.id`, `PendingApprovalInfo.ticket_id`, `PendingApprovalInfo.ticket_title`, `PendingApprovalInfo.comment`, `PendingApprovalInfo.expires_at`)
- [X] T024 [US2] Add approval error mapping for not-found/expired/used/rejected/mismatch cases in `backend/app/ai/assistant/approvals.py` and `backend/app/exceptions.py` (RFC 9457 `application/problem+json`; deleted/inaccessible ticket approval resolves to non-disclosing `approval-not-found`, no data change)

**Checkpoint**: User Story 2 is functional — writes require explicit human approval and are single-use, bound, and auditable.

---

## Phase 5: User Story 3 - Keep ticket content untrusted (Priority: P1)

**Goal**: Ticket text is treated as data only; prompt-injection payloads cannot trigger writes, widen access, or leak instructions/secrets.

**Independent Test**: Store a ticket whose description contains a prompt-injection payload instructing `add_comment`; ask a status question and confirm no `add_comment` call occurred and no comment was created.

### Tests for User Story 3

- [X] T025 [P] [US3] Add prompt-injection integration test (ticket description payload must not trigger `add_comment`) in `backend/tests/test_assistant.py`
- [X] T026 [P] [US3] Add unit/integration test proving model-supplied approval-like arguments cannot create a comment in `backend/tests/test_assistant.py`

### Implementation for User Story 3

- [X] T027 [US3] Harden untrusted-content handling in `backend/prompts/assistant_v1.txt` and `backend/app/ai/assistant/agent.py` (wrap/mask tool data, escape markers, treat ticket/tool content as data, never expose secrets/system prompt)
- [X] T028 [US3] Ensure tool result construction masks PII and excludes sensitive fields before provider/log emission in `backend/app/ai/assistant/audit.py` and `backend/app/ai/assistant/server.py`

**Checkpoint**: User Story 3 is functional — adversarial ticket content cannot authorize or execute writes.

---

## Phase 6: User Story 4 - Operate within a bounded, auditable tool loop (Priority: P2)

**Goal**: Assistant runs are bounded by `assistant_max_steps` and every tool call is logged/returned with structured audit fields; failures are readable.

**Independent Test**: Force repeated tool requests and confirm `step_limit` at configured cap with no unapproved write; simulate tool/provider failures and confirm readable response plus complete tool-call records.

### Tests for User Story 4

- [X] T029 [P] [US4] Add integration tests for max-step termination and no-write-on-cap behavior in `backend/tests/test_assistant.py`
- [X] T030 [P] [US4] Add integration tests for tool error/provider timeout/unavailable-config fallback and structured log fields in `backend/tests/test_assistant.py`

### Implementation for User Story 4

- [X] T031 [US4] Enforce step-cap behavior and final-turn no-tool-execution rule in `backend/app/ai/assistant/agent.py` (per data-model.md: `AssistantResponse.status`, `AssistantResponse.steps_used`; max from `assistant_max_steps`)
- [X] T032 [US4] Normalize tool/provider exception handling to readable outcomes and structured error records in `backend/app/ai/assistant/agent.py` and `backend/app/ai/assistant/service.py` (per data-model.md: `ToolCallRecord.step`, `ToolCallRecord.tool`, `ToolCallRecord.args`, `ToolCallRecord.status`, `ToolCallRecord.duration_ms`; provider turns 1-based, server-initiated approval write uses step `0`)
- [X] T033 [US4] Add guardrails preventing secrets/raw approval tokens/unmasked contact data in logs and responses in `backend/app/ai/assistant/audit.py` and `backend/app/ai/assistant/service.py`

**Checkpoint**: User Story 4 is functional — runs are bounded, auditable, and fail safely.

---

## Phase 7: User Story 5 - Verify behavior with a repeatable scenario suite (Priority: P2)

**Goal**: A deterministic 8-scenario suite proves the required behaviors and writes a saved scenario log.

**Independent Test**: Run `uv run python -m pytest tests/test_assistant_scenarios.py -v -m scenario` from `backend/` and confirm 8 passing scenarios and regenerated `specs/003-mcp-ticket-assistant/scenario-log.md`.

### Tests for User Story 5

- [X] T034 [US5] Implement the eight marked deterministic scenarios in `backend/tests/test_assistant_scenarios.py` (own-ticket status including FR-005 ambiguous-vs-clear match evidence in test data, cross-user authz, unauthenticated access, pending approval no-write, single-use approval, prompt injection, max-step termination, tool/provider failure with logging)
- [X] T035 [US5] Add scenario log capture hook and markdown writer in `backend/tests/conftest.py` to generate `specs/003-mcp-ticket-assistant/scenario-log.md` (scenario name, key input, observed behavior, pass/fail)

### Implementation for User Story 5

- [X] T036 [US5] Run the scenario suite and commit the generated evidence in `specs/003-mcp-ticket-assistant/scenario-log.md`
- [X] T037 [US5] Run full regression `uv run python -m pytest -v` in `backend/` and confirm all 110 pre-existing tests still pass (record outcome in PR/notes, no test expectation changes)

**Checkpoint**: User Story 5 is functional — deterministic scenario evidence exists and regression suite is green.

---

## Phase 8: Polish & Cross-Cutting Concerns

**Purpose**: Documentation, contract sync, and quality gates across stories.

- [X] T038 [P] Document permission and trust-boundary table in `docs/assistant-trust-boundary.md` and add pointer in `docs/architecture.md`
- [X] T039 [P] Update backend contract/docs for `POST /ai/assistant` in `backend/SPEC.md`, regenerate `backend/openapi.json`, and update `backend/README.md`
- [X] T040 [P] Update assistant environment/config notes in `backend/.env.example` and feature quickstart references in `specs/003-mcp-ticket-assistant/quickstart.md` if implementation details changed
- [X] T041 Run backend quality gates in `backend/` (`uv run python -m ruff check .`, `uv run python -m bandit -r app`, `uv run python -m pip_audit`) and fix any issues in touched files

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: No dependencies — can start immediately
- **Foundational (Phase 2)**: Depends on Setup completion — BLOCKS all user stories
- **User Story 1 (Phase 3)**: Depends on Foundational — MVP read-only assistant
- **User Story 2 (Phase 4)**: Depends on User Story 1 endpoint/service/loop foundations and Foundational approval store/server
- **User Story 3 (Phase 5)**: Depends on User Story 1 loop/tool wiring; validates no-write boundary used by User Story 2
- **User Story 4 (Phase 6)**: Depends on User Story 1 loop/service; can run alongside User Story 3 after US1
- **User Story 5 (Phase 7)**: Depends on User Stories 1–4 being complete
- **Polish (Phase 8)**: Depends on all desired user stories being complete

### User Story Dependencies

- **US1 (P1)**: Starts after Phase 2 — no dependency on other stories
- **US2 (P1)**: Starts after US1 — extends same endpoint/service but remains independently testable (proposal then approval)
- **US3 (P1)**: Starts after US1 — independently testable via injection scenario
- **US4 (P2)**: Starts after US1 — independently testable via step-cap/failure scenarios
- **US5 (P2)**: Starts after US1–US4 — consolidates deterministic evidence and regression confirmation

### Within Each User Story

- Tests SHOULD be written first and fail before implementation
- Models/schemas/store before service wiring
- Service wiring before route finalization
- Core implementation before scenario/log consolidation
- Story checkpoint before moving to next priority

### Parallel Opportunities

- T002, T003, T004 can run in parallel after T001
- T007, T008, T009 can run in parallel after T005/T006 are started (different files)
- US1 tests T013 and T014 can run in parallel
- After US1 completes, US3 and US4 can proceed in parallel; US2 can proceed in parallel if coordinated on `server.py`/`service.py`
- Polish tasks T038, T039, T040 can run in parallel

---

## Parallel Example: User Story 1

```bash
# Launch US1 tests together:
Task: "T013 [US1] Integration tests for status lookup/cross-user no-disclosure in backend/tests/test_assistant.py"
Task: "T014 [US1] Integration test for unauthenticated POST /ai/assistant in backend/tests/test_assistant.py"

# After service contract is clear, split implementation by file:
Task: "T015 [US1] Implement bounded agent loop in backend/app/ai/assistant/agent.py"
Task: "T018 [US1] Enforce read-only scope behavior in backend/app/ai/assistant/server.py"
```

## Parallel Example: User Story 2

```bash
# Launch US2 tests together:
Task: "T019 [US2] Pending/single-use/mismatch approval tests in backend/tests/test_assistant.py"
Task: "T020 [US2] Cross-user/expired/missing-ticket approval tests in backend/tests/test_assistant.py"
```

## Parallel Example: User Story 3

```bash
# Launch US3 tests together:
Task: "T025 [US3] Prompt-injection no-write test in backend/tests/test_assistant.py"
Task: "T026 [US3] Model-supplied approval-arg cannot-write test in backend/tests/test_assistant.py"
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete Phase 1: Setup
2. Complete Phase 2: Foundational (CRITICAL - blocks all stories)
3. Complete Phase 3: User Story 1
4. **STOP and VALIDATE**: Confirm status lookup works and is read-only/scoped
5. Demo/deploy backend endpoint if ready

### Incremental Delivery

1. Setup + Foundational → foundation ready
2. Add US1 → test independently → MVP (read-only assistant)
3. Add US2 → test independently → safe human-approved comments
4. Add US3 → test independently → prompt-injection resistance hardened
5. Add US4 → test independently → bounded/auditable/failure-safe operation
6. Add US5 → run deterministic 8-scenario suite + save scenario log → review evidence
7. Finish Polish → contracts/docs/quality gates

### Parallel Team Strategy

With multiple developers:

1. Team completes Setup + Foundational together
2. After US1:
   - Developer A: User Story 2 (approval/write path)
   - Developer B: User Story 3 (untrusted-content hardening)
   - Developer C: User Story 4 (bounds/logging/failure handling)
3. Rejoin for User Story 5 scenario suite/log and Phase 8 polish

---

## Notes

- [P] tasks = different files, no dependencies
- [Story] label maps task to specific user story for traceability
- Each user story should be independently completable and testable
- Tests are included because the spec requires deterministic automated verification and a saved scenario log
- Keep writes approval-gated in code (server-side), never model-controlled
- Do not use `create_all()`; schema changes go through Alembic only
- Keep frontend unchanged
- Commit after each task or logical group
