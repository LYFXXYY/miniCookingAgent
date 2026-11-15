"""Structured session memory and context compaction policy."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable


Summary = dict[str, Any]
Summarizer = Callable[[dict[str, Any]], Awaitable[Summary]]


@dataclass
class CompactionResult:
    level: int
    messages: list[dict[str, Any]]
    state: dict[str, Any]
    summary: Summary = field(default_factory=dict)
    fallback_used: bool = False


def empty_session_state(*, backend: str = "kg") -> dict[str, Any]:
    return {
        "backend": backend,
        "current_recipe": None,
        "user_preferences": {},
        "recent_candidates": [],
        "pending_card": None,
        "last_retrieval": None,
    }


def _compact_tool_content(content: Any, limit: int = 1000) -> str:
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return text
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text[:limit].rstrip() + "...(截断)"
    if not isinstance(parsed, dict):
        return text[:limit].rstrip() + "...(截断)"
    compact = {
        key: parsed[key]
        for key in ("ok", "source", "message", "data", "meta", "error")
        if key in parsed
    }
    rendered = json.dumps(compact, ensure_ascii=False, default=str)
    return rendered if len(rendered) <= limit else rendered[:limit].rstrip() + "...(截断)"


def sanitize_message(message: dict[str, Any]) -> dict[str, Any]:
    """Remove private reasoning and stream/debug-only fields from memory."""
    cleaned = {
        key: copy.deepcopy(value)
        for key, value in message.items()
        if key
        not in {
            "reasoning_content",
            "thinking",
            "debug",
            "raw_response",
            "stream_chunks",
        }
    }
    if cleaned.get("role") == "tool":
        cleaned["content"] = _compact_tool_content(cleaned.get("content", ""))
    return cleaned


class MemoryCompactor:
    """Apply the agreed 50% / 70% / 85% compaction levels."""

    async def compact(
        self,
        *,
        messages: list[dict[str, Any]],
        state: dict[str, Any],
        current_tokens: int,
        max_context_tokens: int,
        summarizer: Summarizer | None = None,
        previous_summary: Summary | None = None,
    ) -> CompactionResult:
        if max_context_tokens <= 0:
            raise ValueError("max_context_tokens must be positive")
        ratio = max(0.0, current_tokens / max_context_tokens)
        sanitized = [sanitize_message(item) for item in messages]
        stable_state = copy.deepcopy(state)

        if ratio < 0.50:
            return CompactionResult(
                level=0,
                messages=sanitized,
                state=stable_state,
                summary=copy.deepcopy(previous_summary or {}),
            )

        if ratio < 0.70:
            return CompactionResult(
                level=1,
                messages=sanitized[-12:],
                state=stable_state,
                summary=copy.deepcopy(previous_summary or {}),
            )

        if ratio < 0.85:
            summary: Summary = {}
            fallback = False
            if summarizer is not None:
                try:
                    summary = await summarizer(
                        {
                            "previous_summary": copy.deepcopy(previous_summary or {}),
                            "state": stable_state,
                            "messages": sanitized,
                            "required_fields": [
                                "current_topic",
                                "confirmed_facts",
                                "user_preferences",
                                "open_questions",
                                "evidence_ids",
                            ],
                        }
                    )
                    if not isinstance(summary, dict):
                        raise TypeError("summarizer must return an object")
                except Exception:
                    fallback = True
                    summary = self._deterministic_summary(stable_state, sanitized)
            else:
                fallback = True
                summary = self._deterministic_summary(stable_state, sanitized)
            return CompactionResult(
                level=2,
                messages=sanitized[-8:],
                state=stable_state,
                summary=summary,
                fallback_used=fallback,
            )

        # Emergency mode deliberately avoids a second model dependency.
        return CompactionResult(
            level=3,
            messages=sanitized[-4:],
            state=stable_state,
            summary=self._deterministic_summary(stable_state, sanitized),
            fallback_used=True,
        )

    @staticmethod
    def _deterministic_summary(
        state: dict[str, Any],
        messages: list[dict[str, Any]],
    ) -> Summary:
        recipe = state.get("current_recipe")
        if isinstance(recipe, dict):
            topic = str(recipe.get("name") or recipe.get("dish_name") or "")
        else:
            topic = ""
        last_user = next(
            (
                str(item.get("content") or "")
                for item in reversed(messages)
                if item.get("role") == "user"
            ),
            "",
        )
        return {
            "current_topic": topic,
            "confirmed_facts": [],
            "user_preferences": copy.deepcopy(state.get("user_preferences") or {}),
            "open_questions": [last_user] if last_user else [],
            "evidence_ids": [],
        }


__all__ = [
    "CompactionResult",
    "MemoryCompactor",
    "empty_session_state",
    "sanitize_message",
]
