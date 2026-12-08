"""Server-owned approval issuance, validation, and single-use consumption."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.exceptions import ApprovalError
from app.models import AssistantApproval, Comment, Ticket, User, utc_now
from app.schemas import UserRole

_AGENT = UserRole.AGENT.value
MAX_COMMENT_LENGTH = 1000


@dataclass(frozen=True)
class ApprovedWrite:
    """Trusted approval context captured by the MCP server factory."""

    approval_id: int
    user_id: int
    ticket_id: int
    comment_body: str


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _as_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def ticket_accessible(db: Session, user: User, ticket_id: int) -> Ticket | None:
    """Return an accessible ticket, or ``None`` for missing/out-of-scope ids."""
    ticket = db.get(Ticket, ticket_id)
    if ticket is None:
        return None
    if user.role != _AGENT and ticket.reporter_id != user.id:
        return None
    return ticket


def _approval_not_found() -> ApprovalError:
    return ApprovalError(
        "not-found",
        "Approval Not Found",
        "The approval could not be found. Ask the assistant for a new proposal.",
    )


def issue_approval(
    db: Session,
    *,
    user: User,
    ticket: Ticket,
    comment_body: str,
) -> tuple[AssistantApproval, str]:
    """Insert a pending approval and return it with the raw single-use token."""
    cleaned = comment_body.strip()
    if not cleaned:
        raise ValueError("Comment body must not be empty.")
    if len(cleaned) > MAX_COMMENT_LENGTH:
        raise ValueError(
            f"Comment body must be at most {MAX_COMMENT_LENGTH} characters."
        )

    raw_token = secrets.token_urlsafe(32)
    now = utc_now()
    approval = AssistantApproval(
        token_hash=_hash(raw_token),
        user_id=user.id,
        ticket_id=ticket.id,
        comment_body=cleaned,
        comment_hash=_hash(cleaned),
        status="pending",
        created_at=now,
        expires_at=now
        + timedelta(seconds=settings.assistant_approval_ttl_seconds),
    )
    db.add(approval)
    db.commit()
    db.refresh(approval)
    return approval, raw_token


def validate_approval(
    db: Session, *, raw_token: str, user: User
) -> AssistantApproval:
    """Look up and validate a caller-owned, pending, unexpired approval."""
    approval = db.scalar(
        select(AssistantApproval).where(
            AssistantApproval.token_hash == _hash(raw_token)
        )
    )
    if approval is None or approval.user_id != user.id:
        raise _approval_not_found()

    # Deleted or inaccessible targets are reported as not found so the
    # assistant never discloses whether a ticket exists.
    if ticket_accessible(db, user, approval.ticket_id) is None:
        raise _approval_not_found()

    if approval.status == "used":
        raise ApprovalError(
            "used",
            "Approval Used",
            "The approval has already been used. Ask the assistant for a new proposal.",
        )
    if approval.status == "rejected":
        raise ApprovalError(
            "rejected",
            "Approval Rejected",
            "The approval was already rejected. Ask the assistant for a new proposal.",
        )
    if approval.status != "pending":
        raise _approval_not_found()
    if _as_utc(approval.expires_at) <= utc_now():
        raise ApprovalError(
            "expired",
            "Approval Expired",
            "The approval has expired. Ask the assistant for a new proposal.",
        )
    return approval


def mark_rejected(db: Session, approval_id: int) -> None:
    """Transition a pending approval to ``rejected`` without writing a comment."""
    db.execute(
        update(AssistantApproval)
        .where(
            AssistantApproval.id == approval_id,
            AssistantApproval.status == "pending",
        )
        .values(status="rejected")
        .execution_options(synchronize_session=False)
    )
    db.commit()


def reject_approval(db: Session, *, approval: AssistantApproval) -> None:
    """Reject a pending approval on explicit user request."""
    result = db.execute(
        update(AssistantApproval)
        .where(
            AssistantApproval.id == approval.id,
            AssistantApproval.status == "pending",
        )
        .values(status="rejected")
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        raise ApprovalError(
            "used",
            "Approval Used",
            "The approval has already been used. Ask the assistant for a new proposal.",
        )
    db.commit()


def consume_approval(
    db: Session, *, context: ApprovedWrite
) -> Comment | None:
    """Atomically consume an approval and insert exactly one comment.

    Returns ``None`` when the approval is no longer pending, expired, or owned
    by the context user; in that case no comment is written.
    """
    now = utc_now()
    result = db.execute(
        update(AssistantApproval)
        .where(
            AssistantApproval.id == context.approval_id,
            AssistantApproval.status == "pending",
            AssistantApproval.expires_at > now,
            AssistantApproval.user_id == context.user_id,
        )
        .values(status="used", used_at=now)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        return None

    ticket = db.get(Ticket, context.ticket_id)
    approval = db.get(AssistantApproval, context.approval_id)
    if ticket is None or approval is None:
        db.rollback()
        return None

    comment = Comment(
        ticket_id=context.ticket_id,
        author_id=context.user_id,
        body=context.comment_body,
        created_at=now,
    )
    ticket.updated_at = now
    db.add(comment)
    db.flush()
    approval.comment_id = comment.id
    db.commit()
    db.refresh(comment)
    return comment
