"""Two-phase orchestration for the authenticated assistant endpoint."""

from __future__ import annotations

import logging
import time

from mcp import Client
from sqlalchemy.orm import Session

from app.ai.assistant.agent import UNAVAILABLE_ANSWER, run_agent
from app.ai.assistant.approvals import (
    ApprovedWrite,
    mark_rejected,
    reject_approval,
    validate_approval,
)
from app.ai.assistant.audit import elapsed_ms, record_tool_call
from app.ai.assistant.server import build_ticket_server
from app.exceptions import ApprovalError
from app.models import User
from app.schemas import (
    AddCommentResult,
    AssistantApprovalDecision,
    AssistantRequest,
    AssistantResponse,
    PendingApprovalInfo,
)

logger = logging.getLogger(__name__)


def _approval_required_answer(ticket_id: int) -> str:
    return (
        f"I can post this comment to ticket #{ticket_id}. Nothing has been "
        "posted yet. Approve it to continue."
    )


def _tool_error_text(result: object) -> str:
    content = getattr(result, "content", None) or []
    return "\n".join(getattr(item, "text", "") for item in content)


async def _handle_approval(
    db: Session,
    current_user: User,
    decision: AssistantApprovalDecision,
) -> AssistantResponse:
    approval = validate_approval(
        db,
        raw_token=decision.id,
        user=current_user,
    )

    if decision.decision == "reject":
        reject_approval(db, approval=approval)
        return AssistantResponse(
            status="approval_rejected",
            answer="The proposed comment was not posted.",
        )

    if decision.comment is not None and decision.comment.strip() != approval.comment_body:
        mark_rejected(db, approval.id)
        raise ApprovalError(
            "mismatch",
            "Approval Mismatch",
            "The supplied comment does not match the proposal. "
            "Ask the assistant for a new proposal.",
        )

    context = ApprovedWrite(
        approval_id=approval.id,
        user_id=approval.user_id,
        ticket_id=approval.ticket_id,
        comment_body=approval.comment_body,
    )
    started = time.perf_counter()
    try:
        server = build_ticket_server(db, current_user, approval=context)
        async with Client(server) as mcp_client:
            result = await mcp_client.call_tool(
                "add_comment",
                {
                    "ticket_id": context.ticket_id,
                    "body": context.comment_body,
                },
            )
    except Exception as exc:
        logger.info("Approval tool failure: %s", type(exc).__name__)
        raise ApprovalError(
            "used",
            "Approval Used",
            "The approval is no longer valid. Ask the assistant for a new proposal.",
        ) from exc

    duration = elapsed_ms(started)
    failed = getattr(result, "is_error", False)
    record = record_tool_call(
        step=0,
        tool="add_comment",
        args={
            "ticket_id": context.ticket_id,
            "body": context.comment_body,
        },
        status="error" if failed else "ok",
        duration_ms=duration,
    )

    if failed:
        error_text = _tool_error_text(result)
        if "not found" in error_text.lower():
            raise ApprovalError(
                "not-found",
                "Approval Not Found",
                "The approval could not be found. "
                "Ask the assistant for a new proposal.",
            )
        raise ApprovalError(
            "used",
            "Approval Used",
            "The approval is no longer valid. "
            "Ask the assistant for a new proposal.",
        )

    created = AddCommentResult.model_validate(result.structured_content)
    return AssistantResponse(
        status="completed",
        answer=f"Comment posted to ticket #{created.ticket_id}.",
        tool_calls=[record],
        steps_used=0,
    )


async def handle_assistant_request(
    db: Session,
    current_user: User,
    payload: AssistantRequest,
) -> AssistantResponse:
    """Answer a question or execute/deny an explicit approval decision."""
    if payload.approval is not None:
        return await _handle_approval(db, current_user, payload.approval)

    outcome = await run_agent(db, current_user, payload.message)
    proposal = outcome.proposal
    if outcome.status == "approval_required" and proposal is not None:
        if proposal.approval_id is None or proposal.expires_at is None:
            return AssistantResponse(
                status="unavailable",
                answer=UNAVAILABLE_ANSWER,
                tool_calls=outcome.tool_calls,
                steps_used=outcome.steps_used,
            )
        return AssistantResponse(
            status="approval_required",
            answer=_approval_required_answer(proposal.ticket_id),
            pending_approval=PendingApprovalInfo(
                id=proposal.approval_id,
                ticket_id=proposal.ticket_id,
                ticket_title=proposal.ticket_title,
                comment=proposal.comment,
                expires_at=proposal.expires_at,
            ),
            tool_calls=outcome.tool_calls,
            steps_used=outcome.steps_used,
        )

    return AssistantResponse(
        status=outcome.status,
        answer=outcome.answer,
        tool_calls=outcome.tool_calls,
        steps_used=outcome.steps_used,
    )
