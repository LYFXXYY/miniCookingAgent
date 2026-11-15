"""Programmatic Agent facade used by CLI evaluation scripts."""

from __future__ import annotations

import uuid
import json
import os
from typing import Any, AsyncIterator

from backend.agent_runtime import AgentRuntime
from backend.model_adapter import OpenAIChatCompletionsAdapter
from backend.prompts import get_system_prompt
from backend.retrieval_context import request_retrieval_context
from backend.tool_registry import build_agent_tools


def _history(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in messages:
        role = str(item.get("role") or item.get("type") or "")
        role = {"human": "user", "ai": "assistant"}.get(role, role)
        if role not in {"user", "assistant"}:
            continue
        result.append({"role": role, "content": str(item.get("content") or "")})
    return result


def _evaluation_memory(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Recover compact structured state from evaluator traces.

    Production sessions persist this state in SQLite.  The CLI evaluator only
    passes an in-memory message list, so reconstruct the same high-value fields
    from prior tool traces instead of forcing the model to infer them from prose.
    """
    state: dict[str, Any] = {
        "current_recipe": None,
        "recent_candidates": [],
        "last_query": None,
    }
    for item in messages:
        trace = item.get("rag_trace") if isinstance(item, dict) else None
        calls = trace.get("tool_calls") if isinstance(trace, dict) else None
        if not isinstance(calls, list):
            continue
        for call in calls:
            if not isinstance(call, dict) or call.get("tool_name") not in {
                "search_recipes",
                "recipe_query_tool",
            }:
                continue
            arguments = call.get("args") if isinstance(call.get("args"), dict) else {}
            result = call.get("result") if isinstance(call.get("result"), dict) else {}
            mode = str(arguments.get("mode") or "")
            dish = str(arguments.get("dish") or "").strip()
            state["last_query"] = arguments
            data = result.get("data") if isinstance(result.get("data"), dict) else {}
            candidates = data.get("candidates") if isinstance(data.get("candidates"), list) else []
            names = [
                str(candidate.get("dish_name") or candidate.get("name") or "").strip()
                for candidate in candidates
                if isinstance(candidate, dict)
            ]
            names = list(dict.fromkeys(name for name in names if name))
            if mode == "dish" and dish:
                # Even a local miss remains the conversation topic for a
                # subsequent pronoun or a user-approved web fallback.
                state["current_recipe"] = str(data.get("dish_name") or dish)
                state["recent_candidates"] = []
            elif mode == "combo":
                state["recent_candidates"] = names[:8]
                state["current_recipe"] = names[0] if len(names) == 1 else None
    return state


def _choice_prompt(result: Any) -> dict[str, Any] | None:
    if not isinstance(result, dict):
        return None
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    candidates = data.get("candidates") if isinstance(data.get("candidates"), list) else []
    options = []
    for index, candidate in enumerate(candidates[:5]):
        if not isinstance(candidate, dict):
            continue
        name = str(candidate.get("dish_name") or "").strip()
        if not name:
            continue
        options.append(
            {
                "key": chr(ord("A") + index),
                "label": name,
                "send_text": f"请介绍{name}的完整做法",
                "candidate_id": str(candidate.get("cook_id") or name),
            }
        )
    if len(options) < 2:
        return None
    return {
        "id": f"eval_choice_{uuid.uuid4().hex[:12]}",
        "type": "recipe_candidates",
        "question": "找到多道候选菜，请选择一道。",
        "options": options,
    }


async def stream_search_agent(
    user_text: str,
    history: list[dict[str, Any]] | None = None,
    *,
    backend: str = "kg",
    allow_web_fallback: bool = False,
    adapter: OpenAIChatCompletionsAdapter | None = None,
) -> AsyncIterator[dict[str, Any]]:
    trace: dict[str, Any] = {"tool_calls": []}
    memory = _evaluation_memory(history or [])
    system_prompt = (
        f"{get_system_prompt(evaluation=True)}\n\n"
        f"<session_memory>{json.dumps(memory, ensure_ascii=False)}</session_memory>"
    )
    with request_retrieval_context(backend, allow_web_fallback=allow_web_fallback):
        runtime = AgentRuntime(
            adapter=adapter or OpenAIChatCompletionsAdapter.from_env(),
            tools=build_agent_tools(),
            max_rounds=int(os.getenv("MAX_TOOL_TURNS", "8")),
            max_tool_calls=int(os.getenv("MAX_TOTAL_TOOL_CALLS", "16")),
        )
        async for event in runtime.run(
            user_text,
            history=_history(history or []),
            system_prompt=system_prompt,
            backend=backend,
        ):
            if event.get("type") == "assistant.delta":
                yield {"type": "content", "content": event.get("content", "")}
            elif event.get("type") == "tool.completed":
                result = event.get("result")
                trace["tool_calls"].append(
                    {
                        "tool_name": event.get("tool_name"),
                        "args": event.get("arguments") or {},
                        "result": result,
                    }
                )
                prompt = _choice_prompt(result)
                if prompt:
                    trace["choice_prompt"] = prompt
            elif event.get("type") == "usage.updated":
                trace["token_usage"] = event.get("usage") or {}
    yield {"type": "trace", "rag_trace": trace}


__all__ = ["stream_search_agent"]
