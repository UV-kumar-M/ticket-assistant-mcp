"""Per-request MCP ticket server with exactly three identity-bound tools."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.ai.assistant.approvals import (
    ApprovedWrite,
    consume_approval,
    issue_approval,
    ticket_accessible,
)
from app.models import Comment, Ticket, User
from app.schemas import (
    AddCommentResult,
    CommentView,
    SearchTicketsResult,
    TicketDetail,
    TicketSummary,
    UserRole,
)

SERVER_NAME = "ticket-assistant"
SERVER_VERSION = "0.1.0"
MAX_COMMENTS = 20

_READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
_WRITE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=False,
)


def _escape_like(value: str) -> str:
    """Escape SQL LIKE wildcards so the query is treated as literal text."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _summary(ticket: Ticket) -> TicketSummary:
    return TicketSummary(
        id=ticket.id,
        title=ticket.title,
        status=ticket.status,
        priority=ticket.priority,
        category=ticket.category,
        updated_at=ticket.updated_at,
    )


def _comment_view(comment: Comment) -> CommentView:
    return CommentView(
        id=comment.id,
        author_id=comment.author_id,
        body=comment.body,
        created_at=comment.created_at,
    )


def build_ticket_server(
    db: Session,
    current_user: User,
    approval: ApprovedWrite | None = None,
) -> MCPServer:
    """Build an MCP server whose tools trust only these captured arguments."""
    mcp = MCPServer(SERVER_NAME, version=SERVER_VERSION)

    def _scope_conditions() -> list:
        if current_user.role != UserRole.AGENT.value:
            return [Ticket.reporter_id == current_user.id]
        return []

    @mcp.tool(
        name="search_tickets",
        description=(
            "Search accessible support tickets by title, description, or comment "
            "text. Returns scoped matches ordered by most recently updated."
        ),
        annotations=_READ_ONLY,
    )
    async def search_tickets(query: str, limit: int = 10) -> SearchTicketsResult:
        cleaned = query.strip()
        if not 1 <= len(cleaned) <= 200:
            raise ToolError("Search query must be 1-200 characters.")
        if not 1 <= limit <= 25:
            raise ToolError("Search limit must be between 1 and 25.")

        pattern = f"%{_escape_like(cleaned)}%"
        conditions = [
            *_scope_conditions(),
            or_(
                Ticket.title.ilike(pattern, escape="\\"),
                Ticket.description.ilike(pattern, escape="\\"),
                Ticket.comments.any(Comment.body.ilike(pattern, escape="\\")),
            ),
        ]
        total = (
            db.scalar(select(func.count()).select_from(Ticket).where(*conditions))
            or 0
        )
        tickets = db.scalars(
            select(Ticket)
            .where(*conditions)
            .order_by(Ticket.updated_at.desc(), Ticket.id.desc())
            .limit(limit)
        ).all()
        return SearchTicketsResult(
            items=[_summary(ticket) for ticket in tickets],
            total=total,
        )

    @mcp.tool(
        name="get_ticket",
        description=(
            "Return an accessible ticket with its description and up to the 20 "
            "most recent comments. Missing and inaccessible tickets are both "
            "reported as not found."
        ),
        annotations=_READ_ONLY,
    )
    async def get_ticket(ticket_id: int) -> TicketDetail:
        if ticket_id < 1:
            raise ToolError("Ticket not found.")
        ticket = ticket_accessible(db, current_user, ticket_id)
        if ticket is None:
            raise ToolError("Ticket not found.")

        recent_comments = db.scalars(
            select(Comment)
            .where(Comment.ticket_id == ticket.id)
            .order_by(Comment.created_at.desc(), Comment.id.desc())
            .limit(MAX_COMMENTS)
        ).all()
        comments = [_comment_view(item) for item in reversed(recent_comments)]
        summary = _summary(ticket)
        return TicketDetail(
            **summary.model_dump(),
            description=ticket.description,
            reporter_id=ticket.reporter_id,
            created_at=ticket.created_at,
            comments=comments,
        )

    @mcp.tool(
        name="add_comment",
        description=(
            "Propose a comment on an accessible ticket. In the model path this "
            "only creates a pending approval; it never posts a comment."
        ),
        annotations=_WRITE,
    )
    async def add_comment(ticket_id: int, body: str) -> AddCommentResult:
        cleaned = body.strip()
        if ticket_id < 1:
            raise ToolError("Ticket not found.")
        if not cleaned:
            raise ToolError("Comment body must not be empty.")
        if len(cleaned) > 1000:
            raise ToolError("Comment body must be at most 1000 characters.")

        ticket = ticket_accessible(db, current_user, ticket_id)
        if ticket is None:
            raise ToolError("Ticket not found.")

        if approval is None:
            try:
                pending, raw_token = issue_approval(
                    db,
                    user=current_user,
                    ticket=ticket,
                    comment_body=cleaned,
                )
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            return AddCommentResult(
                status="approval_required",
                approval_id=raw_token,
                ticket_id=ticket.id,
                ticket_title=ticket.title,
                comment=pending.comment_body,
                comment_id=None,
                expires_at=pending.expires_at,
            )

        if (
            approval.user_id != current_user.id
            or approval.ticket_id != ticket_id
            or approval.comment_body != cleaned
        ):
            raise ToolError("Approved comment does not match.")
        comment = consume_approval(db, context=approval)
        if comment is None:
            raise ToolError("Approval is no longer valid.")
        return AddCommentResult(
            status="created",
            approval_id=None,
            ticket_id=ticket.id,
            ticket_title=ticket.title,
            comment=comment.body,
            comment_id=comment.id,
            expires_at=None,
        )

    return mcp
