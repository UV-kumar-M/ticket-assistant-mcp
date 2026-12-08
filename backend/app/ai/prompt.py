"""Versioned prompt loading."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

TRIAGE_PROMPT_VERSION = "triage_v1"
SUPPORT_CHAT_PROMPT_VERSION = "support_chat_v1"
ASSISTANT_PROMPT_VERSION = "assistant_v1"
_PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"


@lru_cache(maxsize=8)
def load_prompt(name: str) -> str:
    """Load a prompt text file from backend/prompts."""
    path = _PROMPTS_DIR / name
    return path.read_text(encoding="utf-8").strip()
