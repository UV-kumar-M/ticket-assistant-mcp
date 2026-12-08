"""Structured, PII-masked audit records for assistant tool calls."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Mapping
from typing import Any

from app.ai.pii import mask_pii
from app.schemas import ToolCallRecord, ToolCallStatus

logger = logging.getLogger(__name__)

MAX_ARG_STRING_LENGTH = 1000


def _mask_value(value: Any) -> Any:
    """Recursively PII-mask and truncate a value before logging."""
    if isinstance(value, str):
        return mask_pii(value)[:MAX_ARG_STRING_LENGTH]
    if isinstance(value, Mapping):
        return {str(key): _mask_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set):
        return [_mask_value(item) for item in value]
    if value is None or isinstance(value, bool | int | float):
        return value
    return _mask_value(str(value))


def mask_arguments(args: Mapping[str, Any]) -> dict[str, Any]:
    """Return a redacted copy of tool arguments."""
    return {str(key): _mask_value(value) for key, value in args.items()}


def elapsed_ms(started_at: float) -> float:
    """Return monotonic elapsed milliseconds, rounded to one decimal."""
    return round((time.perf_counter() - started_at) * 1000, 1)


def record_tool_call(
    *,
    step: int,
    tool: str,
    args: Mapping[str, Any],
    status: ToolCallStatus,
    duration_ms: float,
) -> ToolCallRecord:
    """Emit one structured JSON log record and return the redacted record."""
    record = ToolCallRecord(
        step=step,
        tool=tool,
        args=mask_arguments(args),
        status=status,
        duration_ms=duration_ms,
    )
    payload = {"event": "assistant_tool_call", **record.model_dump()}
    logger.info(
        json.dumps(payload, sort_keys=True),
        extra={"assistant_tool_call": record.model_dump()},
    )
    return record
