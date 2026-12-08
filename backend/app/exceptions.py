"""Domain exceptions and RFC 7807/9457 Problem Details handlers."""

from __future__ import annotations

import logging
from collections.abc import Mapping

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

PROBLEM_BASE = "https://example.com/problems"
PROBLEM_MEDIA_TYPE = "application/problem+json"


class DomainError(Exception):
    """Base class for expected, client-facing domain errors."""


class UserNotFoundError(DomainError):
    """Raised when a referenced user does not exist."""

    def __init__(self, user_id: int) -> None:
        self.user_id = user_id
        super().__init__(f"User with id {user_id} does not exist.")


class DuplicateEmailError(DomainError):
    """Raised when a user email is already registered."""

    def __init__(self, email: str) -> None:
        self.email = email
        super().__init__(f"A user with email '{email}' already exists.")


class TicketNotFoundError(DomainError):
    """Raised when a referenced ticket does not exist."""

    def __init__(self, ticket_id: int) -> None:
        self.ticket_id = ticket_id
        super().__init__(f"Ticket with id {ticket_id} does not exist.")


class ApprovalError(DomainError):
    """Raised for invalid, expired, replayed, or mismatched approvals."""

    def __init__(self, code: str, title: str, detail: str) -> None:
        self.code = code
        self.title = title
        self.detail_text = detail
        super().__init__(detail)


class ValidationErrorDetail(BaseModel):
    """A single field-level validation failure."""

    field: str
    message: str
    type: str


class ProblemDetails(BaseModel):
    """RFC 7807/9457 Problem Details body."""

    type: str
    title: str
    status: int
    detail: str
    instance: str


class ValidationProblemDetails(ProblemDetails):
    """Problem Details extended with field-level validation errors."""

    errors: list[ValidationErrorDetail]


def _problem_response(
    request: Request,
    *,
    problem_type: str,
    title: str,
    status_code: int,
    detail: str,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Build an ``application/problem+json`` response."""
    problem = ProblemDetails(
        type=f"{PROBLEM_BASE}/{problem_type}",
        title=title,
        status=status_code,
        detail=detail,
        instance=request.url.path,
    )
    return JSONResponse(
        status_code=status_code,
        content=problem.model_dump(),
        media_type=PROBLEM_MEDIA_TYPE,
        headers=headers,
    )


async def user_not_found_handler(
    request: Request, exc: UserNotFoundError
) -> JSONResponse:
    """Return ``404`` when a referenced user is missing."""
    return _problem_response(
        request,
        problem_type="user-not-found",
        title="User Not Found",
        status_code=404,
        detail=str(exc),
    )


async def duplicate_email_handler(
    request: Request, exc: DuplicateEmailError
) -> JSONResponse:
    """Return ``409`` when a user email is already registered."""
    return _problem_response(
        request,
        problem_type="email-conflict",
        title="Email Conflict",
        status_code=409,
        detail=str(exc),
    )


async def ticket_not_found_handler(
    request: Request, exc: TicketNotFoundError
) -> JSONResponse:
    """Return ``404`` when a referenced ticket is missing."""
    return _problem_response(
        request,
        problem_type="ticket-not-found",
        title="Ticket Not Found",
        status_code=404,
        detail=str(exc),
    )


async def approval_error_handler(
    request: Request, exc: ApprovalError
) -> JSONResponse:
    """Return ``409`` Problem Details for an invalid approval transition."""
    return _problem_response(
        request,
        problem_type=f"approval-{exc.code}",
        title=exc.title,
        status_code=409,
        detail=exc.detail_text,
    )


async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Return ``422`` with a clean, flattened list of validation errors."""
    errors: list[ValidationErrorDetail] = []
    for error in exc.errors():
        location = [
            str(part)
            for part in error.get("loc", ())
            if part not in {"body", "query", "path", "header", "cookie"}
        ]
        errors.append(
            ValidationErrorDetail(
                field=".".join(location) or "body",
                message=error.get("msg", "Invalid value."),
                type=error.get("type", "value_error"),
            )
        )

    problem = ValidationProblemDetails(
        type=f"{PROBLEM_BASE}/validation-error",
        title="Validation Error",
        status=422,
        detail="Request validation failed.",
        instance=request.url.path,
        errors=errors,
    )
    return JSONResponse(
        status_code=422,
        content=problem.model_dump(),
        media_type=PROBLEM_MEDIA_TYPE,
    )


async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    """Render framework-raised HTTP errors as Problem Details."""
    titles = {
        400: ("bad-request", "Bad Request"),
        401: ("unauthorized", "Unauthorized"),
        403: ("forbidden", "Forbidden"),
        404: ("not-found", "Not Found"),
        405: ("method-not-allowed", "Method Not Allowed"),
        409: ("conflict", "Conflict"),
        422: ("validation-error", "Validation Error"),
        429: ("too-many-requests", "Too Many Requests"),
    }
    problem_type, title = titles.get(
        exc.status_code, ("http-error", "HTTP Error")
    )
    return _problem_response(
        request,
        problem_type=problem_type,
        title=title,
        status_code=exc.status_code,
        detail=str(exc.detail),
        headers=exc.headers,
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return a generic ``500`` without leaking stack traces or SQL details."""
    logger.error("Unhandled exception while processing request", exc_info=exc)
    return _problem_response(
        request,
        problem_type="internal-error",
        title="Internal Server Error",
        status_code=500,
        detail="An unexpected error occurred.",
    )
