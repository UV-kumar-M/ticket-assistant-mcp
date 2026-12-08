"""AI endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.ai.assistant.service import handle_assistant_request
from app.ai.chat import stream_chat
from app.ai.triage import suggest_triage
from app.auth import CurrentUser
from app.database import get_db
from app.schemas import (
    AssistantRequest,
    AssistantResponse,
    ChatRequest,
    TriageRequest,
    TriageResponse,
)

router = APIRouter(prefix="/ai", tags=["AI"])

DbSession = Annotated[Session, Depends(get_db)]


@router.post(
    "/triage",
    response_model=TriageResponse,
    summary="Suggest ticket triage",
    description=(
        "Returns an AI triage suggestion or a safe manual-triage fallback. "
        "PII is masked before any external provider call."
    ),
)
async def triage_ticket(
    payload: TriageRequest,
    _current_user: CurrentUser,
) -> TriageResponse:
    return await suggest_triage(payload)


@router.post(
    "/chat",
    summary="Stream support assistant response",
    description=(
        "Streams an assistant response as plain text. PII is masked before "
        "any external provider call."
    ),
)
async def chat(
    payload: ChatRequest,
    _current_user: CurrentUser,
) -> StreamingResponse:
    return StreamingResponse(
        stream_chat(payload),
        media_type="text/plain; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/assistant",
    response_model=AssistantResponse,
    summary="Ask the ticket assistant",
    description=(
        "Answers questions from permitted ticket data and proposes comments. "
        "Comments are written only after a separate explicit approval request."
    ),
)
async def assistant(
    payload: AssistantRequest,
    db: DbSession,
    current_user: CurrentUser,
) -> AssistantResponse:
    return await handle_assistant_request(db, current_user, payload)
