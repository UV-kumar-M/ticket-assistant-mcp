"""Bounded provider/MCP tool-calling loop for the ticket assistant."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from mcp import Client
from openai import (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    RateLimitError,
)
from sqlalchemy.orm import Session

from app.ai.assistant.audit import elapsed_ms, record_tool_call
from app.ai.assistant.server import build_ticket_server
from app.ai.client import get_ai_client
from app.ai.pii import mask_pii
from app.ai.prompt import ASSISTANT_PROMPT_VERSION, load_prompt
from app.config import settings
from app.models import User
from app.schemas import (
    AddCommentResult,
    AssistantOutcome,
    ToolCallRecord,
    ToolCallStatus,
)

logger = logging.getLogger(__name__)

STEP_LIMIT_ANSWER = (
    "I stopped after the maximum number of assistant steps. Please narrow "
    "your request or ask about a specific ticket."
)
UNAVAILABLE_ANSWER = (
    "The ticket assistant is temporarily unavailable. Please try again "
    "shortly or use the ticket pages directly."
)
TOOL_FAILURE_ANSWER = (
    "I couldn't complete that request. Please try again or use the ticket "
    "pages directly."
)
DEFAULT_SEARCH_LIMIT = 10

_TRANSIENT_ERRORS = (
    APITimeoutError,
    APIConnectionError,
    RateLimitError,
    InternalServerError,
    TimeoutError,
)


@dataclass
class AgentOutcome:
    """Result of a bounded assistant loop."""

    status: AssistantOutcome
    answer: str
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    steps_used: int = 0
    proposal: AddCommentResult | None = None


def _tool_schemas(listed_tools: Any) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or "",
                "parameters": tool.input_schema,
            },
        }
        for tool in listed_tools.tools
    ]


def _effective_args(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    effective = dict(args)
    if tool_name == "search_tickets" and "limit" not in effective:
        effective["limit"] = DEFAULT_SEARCH_LIMIT
    return effective


def _result_text(tool_name: str, result: Any) -> str:
    """Serialize a tool result as masked, marker-escaped untrusted data."""
    if result.structured_content is not None:
        raw = json.dumps(result.structured_content, ensure_ascii=True)
    else:
        raw = "\n".join(
            getattr(item, "text", "") for item in (result.content or [])
        )
    masked = mask_pii(raw)
    escaped = masked.replace("<", "&lt;").replace(">", "&gt;")
    return f'<tool_data tool="{tool_name}">\n{escaped}\n</tool_data>'


def _assistant_turn(message: Any, raw_calls: list[dict[str, Any]]) -> dict[str, Any]:
    turn: dict[str, Any] = {
        "role": "assistant",
        "content": getattr(message, "content", None),
    }
    if raw_calls:
        turn["tool_calls"] = raw_calls
    return turn


async def run_agent(
    db: Session,
    current_user: User,
    user_message: str,
) -> AgentOutcome:
    """Run at most ``assistant_max_steps`` provider turns against the MCP server."""
    client = get_ai_client()
    if client is None:
        return AgentOutcome(status="unavailable", answer=UNAVAILABLE_ANSWER)

    server = build_ticket_server(db, current_user)
    records: list[ToolCallRecord] = []
    max_steps = settings.assistant_max_steps

    try:
        async with Client(server) as mcp_client:
            listed = await mcp_client.list_tools()
            tool_schemas = _tool_schemas(listed)
            known_tools = {tool.name for tool in listed.tools}

            messages: list[dict[str, Any]] = [
                {
                    "role": "system",
                    "content": load_prompt(f"{ASSISTANT_PROMPT_VERSION}.txt"),
                },
                {"role": "user", "content": mask_pii(user_message)},
            ]

            for step in range(1, max_steps + 1):
                response = await asyncio.wait_for(
                    client.chat.completions.create(
                        model=settings.groq_model,
                        messages=messages,
                        tools=tool_schemas,
                        tool_choice="auto",
                        temperature=0,
                        timeout=settings.ai_timeout_seconds,
                    ),
                    timeout=settings.ai_timeout_seconds,
                )
                choices = getattr(response, "choices", None) or []
                if not choices:
                    return AgentOutcome(
                        status="unavailable",
                        answer=UNAVAILABLE_ANSWER,
                        tool_calls=records,
                        steps_used=step,
                    )
                message = choices[0].message
                planned_calls = list(getattr(message, "tool_calls", None) or [])

                if not planned_calls:
                    answer = (getattr(message, "content", None) or "").strip()
                    return AgentOutcome(
                        status="completed",
                        answer=answer or TOOL_FAILURE_ANSWER,
                        tool_calls=records,
                        steps_used=step,
                    )

                if step >= max_steps:
                    # Never execute tools after the configured cap.
                    return AgentOutcome(
                        status="step_limit",
                        answer=STEP_LIMIT_ANSWER,
                        tool_calls=records,
                        steps_used=step,
                    )

                raw_calls: list[dict[str, Any]] = []
                normalized_calls: list[tuple[str, str, str]] = []
                for index, call in enumerate(planned_calls):
                    function = getattr(call, "function", None)
                    name = getattr(function, "name", "") or ""
                    arguments = getattr(function, "arguments", "{}") or "{}"
                    call_id = getattr(call, "id", None) or f"call_{step}_{index}"
                    raw_calls.append(
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": arguments,
                            },
                        }
                    )
                    normalized_calls.append((call_id, name, arguments))

                messages.append(_assistant_turn(message, raw_calls))

                for call_id, name, raw_arguments in normalized_calls:
                    started = time.perf_counter()
                    try:
                        parsed = json.loads(raw_arguments)
                        if not isinstance(parsed, dict):
                            raise TypeError("arguments must be an object")
                    except (json.JSONDecodeError, TypeError, ValueError):
                        duration = elapsed_ms(started)
                        record = record_tool_call(
                            step=step,
                            tool=name or "unknown",
                            args={"raw": raw_arguments},
                            status="error",
                            duration_ms=duration,
                        )
                        records.append(record)
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call_id,
                                "content": (
                                    f'<tool_data tool="{name}">\n'
                                    "Invalid tool arguments.\n</tool_data>"
                                ),
                            }
                        )
                        continue

                    if name not in known_tools:
                        duration = elapsed_ms(started)
                        record = record_tool_call(
                            step=step,
                            tool=name or "unknown",
                            args=parsed,
                            status="error",
                            duration_ms=duration,
                        )
                        records.append(record)
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call_id,
                                "content": (
                                    f'<tool_data tool="{name}">\n'
                                    "Unknown tool.\n</tool_data>"
                                ),
                            }
                        )
                        continue

                    effective = _effective_args(name, parsed)
                    proposal: AddCommentResult | None = None
                    try:
                        result = await mcp_client.call_tool(name, parsed)
                    except _TRANSIENT_ERRORS:
                        raise
                    except Exception as exc:  # noqa: BLE001 - tool failures are data
                        logger.info(
                            "Assistant tool failure: %s", type(exc).__name__
                        )
                        duration = elapsed_ms(started)
                        records.append(
                            record_tool_call(
                                step=step,
                                tool=name,
                                args=effective,
                                status="error",
                                duration_ms=duration,
                            )
                        )
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call_id,
                                "content": (
                                    f'<tool_data tool="{name}">\n'
                                    "The tool failed.\n</tool_data>"
                                ),
                            }
                        )
                        continue

                    duration = elapsed_ms(started)
                    status: ToolCallStatus = "ok"
                    if getattr(result, "is_error", False):
                        status = "error"
                    elif (
                        name == "add_comment"
                        and result.structured_content
                        and result.structured_content.get("status")
                        == "approval_required"
                    ):
                        status = "approval_required"
                        proposal = AddCommentResult.model_validate(
                            result.structured_content
                        )

                    records.append(
                        record_tool_call(
                            step=step,
                            tool=name,
                            args=effective,
                            status=status,
                            duration_ms=duration,
                        )
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "content": _result_text(name, result),
                        }
                    )

                    if proposal is not None:
                        return AgentOutcome(
                            status="approval_required",
                            answer=(
                                "A comment is ready for your approval. Nothing "
                                "has been posted yet."
                            ),
                            tool_calls=records,
                            steps_used=step,
                            proposal=proposal,
                        )

            return AgentOutcome(
                status="step_limit",
                answer=STEP_LIMIT_ANSWER,
                tool_calls=records,
                steps_used=max_steps,
            )
    except _TRANSIENT_ERRORS as exc:
        logger.info("Assistant provider failure: %s", type(exc).__name__)
        return AgentOutcome(
            status="unavailable",
            answer=UNAVAILABLE_ANSWER,
            tool_calls=records,
            steps_used=0,
        )
    except Exception as exc:  # noqa: BLE001 - never leak unexpected failures
        logger.info("Assistant loop failure: %s", type(exc).__name__)
        return AgentOutcome(
            status="unavailable",
            answer=UNAVAILABLE_ANSWER,
            tool_calls=records,
            steps_used=0,
        )
