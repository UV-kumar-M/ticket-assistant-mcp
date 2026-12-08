"""Pydantic v2 enums, request/response schemas, and pagination wrappers."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _ensure_utc(dt: datetime) -> datetime:
    """Attach UTC to naive datetimes so JSON responses carry an explicit offset."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


UTCDatetime = Annotated[datetime, AfterValidator(_ensure_utc)]


class UserRole(str, Enum):
    """Role assigned to a user."""

    EMPLOYEE = "employee"
    AGENT = "agent"


class TicketStatus(str, Enum):
    """Lifecycle status of a ticket."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class TicketPriority(str, Enum):
    """Priority of a ticket."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class TicketCategory(str, Enum):
    """Stored ticket category; includes the manual-triage fallback bucket."""

    GENERAL = "general"
    IT = "it"
    ACCESS = "access"
    BILLING = "billing"
    HR = "hr"
    FACILITIES = "facilities"


class TriageCategory(str, Enum):
    """AI-suggested category; excludes the fallback bucket."""

    IT = "it"
    ACCESS = "access"
    BILLING = "billing"
    HR = "hr"
    FACILITIES = "facilities"


class TriageSource(str, Enum):
    """Origin of a triage suggestion."""

    AI = "ai"
    MANUAL_TRIAGE = "manual triage"


class HealthResponse(BaseModel):
    """Liveness response returned by ``GET /health``."""

    status: Literal["ok"] = "ok"


class PaginatedResponse[T](BaseModel):
    """Generic pagination envelope used by all list endpoints."""

    items: list[T]
    total: Annotated[
        int, Field(ge=0, description="Total number of matching records.")
    ]
    limit: Annotated[int, Field(ge=1, le=100)]
    offset: Annotated[int, Field(ge=0)]


class UserCreate(BaseModel):
    """Payload for creating a user."""

    name: Annotated[str, Field(min_length=2, max_length=100, examples=["Ada Lovelace"])]
    email: Annotated[str, Field(max_length=255, examples=["ada@example.com"])]
    password: Annotated[str, Field(min_length=8, max_length=128)]
    role: UserRole = UserRole.EMPLOYEE

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        """Lowercase and validate the email address."""
        normalized = value.strip().lower()
        if not _EMAIL_PATTERN.match(normalized):
            raise ValueError("value is not a valid email address")
        return normalized


class UserRegister(BaseModel):
    """Public registration payload; role is always forced to employee server-side."""

    name: Annotated[str, Field(min_length=2, max_length=100, examples=["Ada Lovelace"])]
    email: Annotated[str, Field(max_length=255, examples=["ada@example.com"])]
    password: Annotated[str, Field(min_length=8, max_length=128)]

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        """Lowercase and validate the email address."""
        normalized = value.strip().lower()
        if not _EMAIL_PATTERN.match(normalized):
            raise ValueError("value is not a valid email address")
        return normalized


class TokenResponse(BaseModel):
    """Bearer token response for successful authentication."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"


class UserResponse(BaseModel):
    """A user as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: str
    role: UserRole
    created_at: UTCDatetime


class TicketCreate(BaseModel):
    """Payload for creating a ticket."""

    title: Annotated[
        str, Field(min_length=3, max_length=120, examples=["Cannot reset my password"])
    ]
    description: Annotated[
        str,
        Field(
            min_length=1,
            max_length=2000,
            examples=["The reset link in the email expires immediately."],
        ),
    ]
    priority: TicketPriority = TicketPriority.MEDIUM
    status: TicketStatus = TicketStatus.OPEN
    category: TicketCategory = TicketCategory.GENERAL
    suggested_reply: Annotated[str | None, Field(max_length=2000)] = None
    ai_category: TicketCategory | None = None
    ai_priority: TicketPriority | None = None
    triage_source: TriageSource | None = None


class TicketPatch(BaseModel):
    """Partial ticket update; only supplied fields are changed."""

    title: Annotated[str | None, Field(min_length=3, max_length=120)] = None
    description: Annotated[str | None, Field(min_length=1, max_length=2000)] = None
    status: TicketStatus | None = None
    priority: TicketPriority | None = None
    category: TicketCategory | None = None
    suggested_reply: Annotated[str | None, Field(max_length=2000)] = None

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> TicketPatch:
        """Reject ``null`` for fields that cannot be null in the database."""
        for field_name in self.model_fields_set:
            if getattr(self, field_name) is None:
                raise ValueError(f"{field_name} may not be null")
        return self


class TicketResponse(BaseModel):
    """A ticket as returned by list and write endpoints."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    description: str
    status: TicketStatus
    priority: TicketPriority
    category: TicketCategory
    suggested_reply: str | None = None
    reporter_id: int
    created_at: UTCDatetime
    updated_at: UTCDatetime
    sla_due_at: UTCDatetime
    is_overdue: bool
    sla_state: Literal["overdue", "due_soon", "on_track"]


class CommentCreate(BaseModel):
    """Payload for creating a comment on a ticket."""

    body: Annotated[
        str,
        Field(
            min_length=1,
            max_length=1000,
            examples=["I can reproduce this consistently."],
        ),
    ]


class CommentResponse(BaseModel):
    """A comment as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int
    author_id: int
    body: str
    created_at: UTCDatetime


class TicketDetailResponse(TicketResponse):
    """A ticket plus its reporter and comments."""

    reporter: UserResponse
    comments: list[CommentResponse] = Field(
        description="Comments ordered by `created_at` ascending."
    )


class UserListResponse(PaginatedResponse[UserResponse]):
    """Paginated users."""


class TicketListResponse(PaginatedResponse[TicketResponse]):
    """Paginated tickets."""


class SlaSummaryResponse(BaseModel):
    """Point-in-time SLA counts for the caller's ticket scope."""

    total: Annotated[int, Field(ge=0)]
    overdue: Annotated[int, Field(ge=0)]
    due_soon: Annotated[int, Field(ge=0)]
    on_track: Annotated[int, Field(ge=0)]


class CommentListResponse(PaginatedResponse[CommentResponse]):
    """Paginated comments."""


class TriageRequest(BaseModel):
    """Draft ticket content submitted for an AI triage suggestion."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: Annotated[str, Field(min_length=3, max_length=120)]
    description: Annotated[str, Field(min_length=1, max_length=2000)]


class TriageLLMOutput(BaseModel):
    """Strict provider-facing triage schema; extra keys are rejected."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    category: TriageCategory
    priority: TicketPriority
    suggested_reply: Annotated[str, Field(min_length=1, max_length=2000)]


class TriageResponse(BaseModel):
    """Triage suggestion returned to the client, including fallbacks."""

    category: TicketCategory
    priority: TicketPriority
    suggested_reply: Annotated[str, Field(min_length=1, max_length=2000)]
    source: TriageSource


class ChatMessage(BaseModel):
    """A single chat turn; system turns are server-owned and rejected."""

    role: Literal["user", "assistant"]
    content: Annotated[str, Field(min_length=1, max_length=4000)]


class ChatRequest(BaseModel):
    """Conversation context sent to the support assistant."""

    messages: Annotated[list[ChatMessage], Field(min_length=1, max_length=20)]


AssistantOutcome = Literal[
    "completed",
    "approval_required",
    "approval_rejected",
    "step_limit",
    "unavailable",
]
ToolCallStatus = Literal["ok", "error", "approval_required", "rejected"]


class AssistantApprovalDecision(BaseModel):
    """Explicit second action approving or rejecting a proposed comment."""

    model_config = ConfigDict(str_strip_whitespace=True)

    id: Annotated[str, Field(min_length=16, max_length=128)]
    decision: Literal["approve", "reject"] = "approve"
    comment: Annotated[str | None, Field(max_length=1000)] = None


class AssistantRequest(BaseModel):
    """Natural-language request or explicit approval decision."""

    model_config = ConfigDict(str_strip_whitespace=True)

    message: Annotated[str, Field(max_length=4000)] = ""
    approval: AssistantApprovalDecision | None = None

    @model_validator(mode="after")
    def require_message_when_no_approval(self) -> AssistantRequest:
        """Reject blank messages unless the request is an approval decision."""
        if self.approval is None and not self.message.strip():
            raise ValueError("message is required when approval is absent")
        return self


class PendingApprovalInfo(BaseModel):
    """A proposed comment awaiting explicit user approval."""

    id: str
    ticket_id: int
    ticket_title: str
    comment: str
    expires_at: UTCDatetime


class ToolCallRecord(BaseModel):
    """Redacted audit record for one MCP tool invocation."""

    step: Annotated[int, Field(ge=0)]
    tool: str
    args: dict[str, Any]
    status: ToolCallStatus
    duration_ms: Annotated[float, Field(ge=0)]


class AssistantResponse(BaseModel):
    """Outcome of one assistant request."""

    status: AssistantOutcome
    answer: str
    pending_approval: PendingApprovalInfo | None = None
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    steps_used: Annotated[int, Field(ge=0)] = 0


class TicketSummary(BaseModel):
    """Scoped ticket summary returned by ``search_tickets``."""

    id: int
    title: str
    status: TicketStatus
    priority: TicketPriority
    category: TicketCategory
    updated_at: UTCDatetime


class SearchTicketsResult(BaseModel):
    """Bounded search result returned by ``search_tickets``."""

    items: list[TicketSummary]
    total: Annotated[int, Field(ge=0)]


class CommentView(BaseModel):
    """Ticket comment exposed to the assistant."""

    id: int
    author_id: int
    body: str
    created_at: UTCDatetime


class TicketDetail(TicketSummary):
    """Ticket detail returned by ``get_ticket``."""

    description: str
    reporter_id: int
    created_at: UTCDatetime
    comments: list[CommentView]


class AddCommentResult(BaseModel):
    """Result of ``add_comment`` in proposal or created mode."""

    status: Literal["approval_required", "created"]
    approval_id: str | None = None
    ticket_id: int
    ticket_title: str
    comment: str
    comment_id: int | None = None
    expires_at: UTCDatetime | None = None
