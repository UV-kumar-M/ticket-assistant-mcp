"""FastAPI application implementing the Ticket API contract in ``SPEC.md``."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    status,
)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.ai.router import router as ai_router
from app.auth import (
    AgentUser,
    CurrentUser,
    create_access_token,
    hash_password,
    verify_password,
)
from app.config import settings
from app.database import get_db
from app.exceptions import (
    ApprovalError,
    DuplicateEmailError,
    TicketNotFoundError,
    UserNotFoundError,
    approval_error_handler,
    duplicate_email_handler,
    http_exception_handler,
    ticket_not_found_handler,
    unhandled_exception_handler,
    user_not_found_handler,
    validation_exception_handler,
)
from app.models import Comment, Ticket, User, utc_now
from app.schemas import (
    CommentCreate,
    CommentListResponse,
    CommentResponse,
    HealthResponse,
    SlaSummaryResponse,
    TicketCreate,
    TicketDetailResponse,
    TicketListResponse,
    TicketPatch,
    TicketPriority,
    TicketResponse,
    TicketStatus,
    TokenResponse,
    UserCreate,
    UserListResponse,
    UserRegister,
    UserResponse,
    UserRole,
)
from app.sla import calculate_sla_due_at, classify_sla

app = FastAPI(
    title="Ticket API with Persistence",
    version="0.1.0",
    description=(
        "A persistent REST API for managing support tickets, users, and comments."
    ),
    servers=[{"url": "http://127.0.0.1:8000", "description": "Local development server"}],
    openapi_tags=[
        {"name": "Health", "description": "Service health checks."},
        {
            "name": "Auth",
            "description": "Registration, login, and current-user identity.",
        },
        {"name": "Users", "description": "Support ticket requesters and agents."},
        {"name": "Tickets", "description": "Support tickets and their lifecycle."},
        {"name": "Comments", "description": "Threaded comments on tickets."},
        {"name": "AI", "description": "AI triage and support assistant."},
    ],
)
app.include_router(ai_router)

app.add_exception_handler(ApprovalError, approval_error_handler)
app.add_exception_handler(UserNotFoundError, user_not_found_handler)
app.add_exception_handler(DuplicateEmailError, duplicate_email_handler)
app.add_exception_handler(TicketNotFoundError, ticket_not_found_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(Exception, unhandled_exception_handler)


@app.middleware("http")
async def catch_unhandled_exceptions(request: Request, call_next):
    """Guarantee a Problem Details body even for unexpected route failures."""
    try:
        return await call_next(request)
    except Exception as exc:  # noqa: BLE001 - converted to a generic 500 response
        return await unhandled_exception_handler(request, exc)


# Explicit-origin CORS; wildcard origins are never combined with credentials.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)


DbSession = Annotated[Session, Depends(get_db)]
TicketId = Annotated[int, Path(ge=1, description="Ticket primary key.")]
Limit = Annotated[int, Query(ge=1, le=100, description="Maximum number of items to return.")]
Offset = Annotated[
    int,
    Query(
        ge=0,
        description="Number of items to skip before collecting the result page.",
    ),
]
StatusFilter = Annotated[
    TicketStatus | None, Query(description="Filter tickets by status.")
]
PriorityFilter = Annotated[
    TicketPriority | None, Query(description="Filter tickets by priority.")
]


def _get_ticket_or_404(db: Session, ticket_id: int) -> Ticket:
    """Return a ticket or raise ``TicketNotFoundError``."""
    ticket = db.get(Ticket, ticket_id)
    if ticket is None:
        raise TicketNotFoundError(ticket_id)
    return ticket


def _ensure_ticket_access(ticket: Ticket, current_user: User) -> None:
    """Allow agents or the ticket's own reporter; reject everyone else."""
    if (
        current_user.role != UserRole.AGENT.value
        and ticket.reporter_id != current_user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access another user's ticket.",
        )


def _ticket_response(ticket: Ticket, now: datetime) -> TicketResponse:
    """Serialize a ticket with SLA state derived from one evaluation instant."""
    sla_state = classify_sla(
        status=ticket.status,
        sla_due_at=ticket.sla_due_at,
        now=now,
    )
    return TicketResponse(
        id=ticket.id,
        title=ticket.title,
        description=ticket.description,
        status=ticket.status,
        priority=ticket.priority,
        category=ticket.category,
        suggested_reply=ticket.suggested_reply,
        reporter_id=ticket.reporter_id,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        sla_due_at=ticket.sla_due_at,
        is_overdue=sla_state == "overdue",
        sla_state=sla_state,
    )


@app.get(
    "/health",
    response_model=HealthResponse,
    tags=["Health"],
    summary="Health check",
    description="Returns a simple liveness response.",
)
def get_health() -> HealthResponse:
    """Return a liveness response."""
    return HealthResponse()


@app.post(
    "/auth/register",
    response_model=UserResponse,
    status_code=201,
    tags=["Auth"],
    summary="Register a user",
    description=(
        "Creates a public `employee` account. Emails are normalized to lowercase "
        "and must be unique across users."
    ),
)
def register_user(payload: UserRegister, db: DbSession) -> User:
    """Register an employee account, rejecting duplicate emails."""
    email = payload.email.strip().lower()
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise DuplicateEmailError(email)

    user = User(
        name=payload.name,
        email=email,
        password_hash=hash_password(payload.password),
        role=UserRole.EMPLOYEE.value,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateEmailError(email) from exc
    db.refresh(user)
    return user


@app.post(
    "/auth/token",
    response_model=TokenResponse,
    tags=["Auth"],
    summary="Issue an access token",
    description=(
        "Exchanges an email and password for a stateless HS256 bearer token. "
        "Invalid credentials always return a generic `401` response."
    ),
)
def login(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: DbSession,
) -> TokenResponse:
    """Authenticate a user and return a bearer token."""
    email = form_data.username.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(form_data.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = create_access_token(subject=str(user.id), role=user.role)
    return TokenResponse(access_token=token)


@app.get(
    "/auth/me",
    response_model=UserResponse,
    tags=["Auth"],
    summary="Get the current user",
    description="Returns the authenticated user derived from the bearer token.",
)
def read_current_user(current_user: CurrentUser) -> User:
    """Return the authenticated user."""
    return current_user


@app.post(
    "/users",
    response_model=UserResponse,
    status_code=201,
    tags=["Users"],
    summary="Create a user",
    description=(
        "Creates a user. Agent role required. Emails are stored lowercased and "
        "must be unique across users."
    ),
)
def create_user(payload: UserCreate, db: DbSession, _agent: AgentUser) -> User:
    """Create a user, rejecting duplicate emails."""
    email = payload.email.strip().lower()
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise DuplicateEmailError(email)

    user = User(
        name=payload.name,
        email=email,
        password_hash=hash_password(payload.password),
        role=payload.role.value,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateEmailError(email) from exc
    db.refresh(user)
    return user


@app.get(
    "/users",
    response_model=UserListResponse,
    tags=["Users"],
    summary="List users",
    description="Returns a paginated list of users. Agent role required.",
)
def list_users(
    db: DbSession,
    _agent: AgentUser,
    limit: Limit = 10,
    offset: Offset = 0,
) -> UserListResponse:
    """Return a page of users along with the pre-pagination total."""
    total = db.scalar(select(func.count()).select_from(User)) or 0
    users = db.scalars(
        select(User).order_by(User.id).limit(limit).offset(offset)
    ).all()
    return UserListResponse(
        items=list(users),
        total=total,
        limit=limit,
        offset=offset,
    )


@app.post(
    "/tickets",
    response_model=TicketResponse,
    status_code=201,
    tags=["Tickets"],
    summary="Create a ticket",
    description=(
        "Creates a ticket reported by the authenticated user. `status` defaults "
        "to `open` and `priority` defaults to `medium` when omitted. Employees "
        "may only create tickets with status `open`; agents may set any initial "
        "status."
    ),
)
def create_ticket(
    payload: TicketCreate, db: DbSession, current_user: CurrentUser
) -> TicketResponse:
    """Create a ticket owned by the authenticated user."""
    if (
        current_user.role != UserRole.AGENT.value
        and payload.status != TicketStatus.OPEN
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only agents can create tickets with a non-open status.",
        )

    now = utc_now()
    has_ai = any(
        value is not None
        for value in (payload.ai_category, payload.ai_priority, payload.triage_source)
    )
    triage_source = payload.triage_source
    if triage_source is None and has_ai:
        triage_source = "ai"

    ticket = Ticket(
        title=payload.title,
        description=payload.description,
        status=payload.status.value,
        priority=payload.priority.value,
        category=payload.category.value,
        suggested_reply=payload.suggested_reply,
        ai_category=payload.ai_category.value if payload.ai_category else None,
        ai_priority=payload.ai_priority.value if payload.ai_priority else None,
        final_category=(payload.category.value if has_ai else None),
        final_priority=(payload.priority.value if has_ai else None),
        overridden=(
            (
                payload.category.value != (payload.ai_category.value if payload.ai_category else None)
                or payload.priority.value != (payload.ai_priority.value if payload.ai_priority else None)
            )
            if has_ai
            else None
        ),
        triage_source=(triage_source.value if hasattr(triage_source, "value") else triage_source),
        reporter_id=current_user.id,
        created_at=now,
        sla_due_at=calculate_sla_due_at(now, payload.priority.value),
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)
    return _ticket_response(ticket, now)


@app.get(
    "/tickets",
    response_model=TicketListResponse,
    tags=["Tickets"],
    summary="List tickets",
    description=(
        "Returns a paginated list of tickets, optionally filtered by status and "
        "priority. Employees only see their own tickets; agents see all. `total` "
        "reflects the role-scoped, filtered count before `limit`/`offset` are "
        "applied."
    ),
)
def list_tickets(
    db: DbSession,
    current_user: CurrentUser,
    status: StatusFilter = None,
    priority: PriorityFilter = None,
    limit: Limit = 10,
    offset: Offset = 0,
) -> TicketListResponse:
    """Return a filtered, ownership-scoped page of tickets."""
    conditions = []
    if current_user.role != UserRole.AGENT.value:
        conditions.append(Ticket.reporter_id == current_user.id)
    if status is not None:
        conditions.append(Ticket.status == status.value)
    if priority is not None:
        conditions.append(Ticket.priority == priority.value)

    total = (
        db.scalar(select(func.count()).select_from(Ticket).where(*conditions)) or 0
    )
    tickets = db.scalars(
        select(Ticket)
        .where(*conditions)
        .order_by(Ticket.id)
        .limit(limit)
        .offset(offset)
    ).all()
    now = utc_now()
    return TicketListResponse(
        items=[_ticket_response(ticket, now) for ticket in tickets],
        total=total,
        limit=limit,
        offset=offset,
    )


@app.get(
    "/tickets/sla-summary",
    response_model=SlaSummaryResponse,
    tags=["Tickets"],
    summary="Get SLA summary",
    description=(
        "Returns SLA counts (`total`, `overdue`, `due_soon`, `on_track`) for "
        "tickets in the authenticated caller's scope. Employees only see their "
        "own tickets; agents see all. Counts always partition: `total == "
        "overdue + due_soon + on_track`."
    ),
)
def get_sla_summary(db: DbSession, current_user: CurrentUser) -> SlaSummaryResponse:
    """Return role-scoped SLA counts computed at one evaluation instant."""
    conditions = []
    if current_user.role != UserRole.AGENT.value:
        conditions.append(Ticket.reporter_id == current_user.id)

    tickets = db.scalars(select(Ticket).where(*conditions)).all()
    now = utc_now()
    counts = {"overdue": 0, "due_soon": 0, "on_track": 0}
    for ticket in tickets:
        state = classify_sla(
            status=ticket.status,
            sla_due_at=ticket.sla_due_at,
            now=now,
        )
        counts[state] += 1

    return SlaSummaryResponse(
        total=len(tickets),
        overdue=counts["overdue"],
        due_soon=counts["due_soon"],
        on_track=counts["on_track"],
    )


@app.get(
    "/tickets/{ticket_id}",
    response_model=TicketDetailResponse,
    tags=["Tickets"],
    summary="Get a ticket",
    description=(
        "Returns a ticket with its reporter and comments ordered by `created_at` "
        "ascending. Employees may only read their own tickets."
    ),
)
def get_ticket(
    ticket_id: TicketId, db: DbSession, current_user: CurrentUser
) -> TicketDetailResponse:
    """Return a single ticket with its reporter and comments."""
    ticket = _get_ticket_or_404(db, ticket_id)
    _ensure_ticket_access(ticket, current_user)

    comments = db.scalars(
        select(Comment)
        .where(Comment.ticket_id == ticket.id)
        .order_by(Comment.created_at, Comment.id)
    ).all()
    now = utc_now()
    return TicketDetailResponse(
        **_ticket_response(ticket, now).model_dump(),
        reporter=UserResponse.model_validate(ticket.reporter),
        comments=[CommentResponse.model_validate(comment) for comment in comments],
    )


@app.patch(
    "/tickets/{ticket_id}",
    response_model=TicketResponse,
    tags=["Tickets"],
    summary="Update a ticket",
    description=(
        "Partially updates a ticket. Only fields present in the request body are "
        "applied; omitted fields are left unchanged. `updated_at` is refreshed. "
        "Employees may only update their own tickets and may not change `status`."
    ),
)
def update_ticket(
    ticket_id: TicketId,
    payload: TicketPatch,
    db: DbSession,
    current_user: CurrentUser,
) -> TicketResponse:
    """Apply a partial update to an existing, accessible ticket."""
    ticket = _get_ticket_or_404(db, ticket_id)
    _ensure_ticket_access(ticket, current_user)

    if (
        current_user.role != UserRole.AGENT.value
        and "status" in payload.model_fields_set
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Employees may not change a ticket's status.",
        )

    updates = payload.model_dump(exclude_unset=True, mode="json")
    for field_name, value in updates.items():
        setattr(ticket, field_name, value)
    ticket.updated_at = utc_now()

    db.add(ticket)
    db.commit()
    db.refresh(ticket)
    return _ticket_response(ticket, utc_now())


@app.delete(
    "/tickets/{ticket_id}",
    status_code=204,
    tags=["Tickets"],
    summary="Delete a ticket",
    description=(
        "Deletes a ticket and cascades the deletion to its comments. Agent role "
        "required. Returns an empty body."
    ),
)
def delete_ticket(
    ticket_id: TicketId, db: DbSession, _agent: AgentUser
) -> Response:
    """Delete a ticket and its comments."""
    ticket = _get_ticket_or_404(db, ticket_id)
    db.delete(ticket)
    db.commit()
    return Response(status_code=204)


@app.post(
    "/tickets/{ticket_id}/comments",
    response_model=CommentResponse,
    status_code=201,
    tags=["Comments"],
    summary="Create a comment",
    description=(
        "Adds a comment to an accessible ticket on behalf of the authenticated "
        "user. Employees may only comment on their own tickets."
    ),
)
def create_comment(
    ticket_id: TicketId,
    payload: CommentCreate,
    db: DbSession,
    current_user: CurrentUser,
) -> Comment:
    """Create a comment on an existing, accessible ticket."""
    ticket = _get_ticket_or_404(db, ticket_id)
    _ensure_ticket_access(ticket, current_user)

    comment = Comment(
        ticket_id=ticket_id,
        author_id=current_user.id,
        body=payload.body,
    )
    db.add(comment)
    db.commit()
    db.refresh(comment)
    return comment


@app.get(
    "/tickets/{ticket_id}/comments",
    response_model=CommentListResponse,
    tags=["Comments"],
    summary="List ticket comments",
    description=(
        "Returns a paginated list of an accessible ticket's comments ordered by "
        "`created_at` ascending. `total` reflects the count before "
        "`limit`/`offset` are applied."
    ),
)
def list_comments(
    ticket_id: TicketId,
    db: DbSession,
    current_user: CurrentUser,
    limit: Limit = 10,
    offset: Offset = 0,
) -> CommentListResponse:
    """Return a page of an accessible ticket's comments."""
    ticket = _get_ticket_or_404(db, ticket_id)
    _ensure_ticket_access(ticket, current_user)

    total = (
        db.scalar(
            select(func.count())
            .select_from(Comment)
            .where(Comment.ticket_id == ticket_id)
        )
        or 0
    )
    comments = db.scalars(
        select(Comment)
        .where(Comment.ticket_id == ticket_id)
        .order_by(Comment.created_at, Comment.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return CommentListResponse(
        items=list(comments),
        total=total,
        limit=limit,
        offset=offset,
    )
