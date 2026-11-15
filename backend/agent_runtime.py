"""Provider-neutral agent loop built around native tool calls.

The runtime owns orchestration only: a model adapter produces one streamed turn,
registered tools execute validated arguments, and tool results are appended using
the OpenAI chat-completions message contract.  Retrieval policy and persistence
stay outside this module.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Protocol


PROTOCOL_VERSION = 2


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ModelTurn:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    reasoning_content: str = ""
    usage: dict[str, Any] | None = None


ToolHandler = Callable[[dict[str, Any]], Any | Awaitable[Any]]


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler

    def openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ModelAdapter(Protocol):
    async def stream_turn(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[dict[str, Any]]: ...


async def _execute_tool_handler(
    tool: ToolDefinition,
    arguments: dict[str, Any],
) -> Any:
    """Execute one tool while keeping model-correctable argument errors in-band."""
    try:
        result = tool.handler(arguments)
        if inspect.isawaitable(result):
            return await result
        if not inspect.iscoroutinefunction(tool.handler):
            # Synchronous production tools normally perform blocking retrieval
            # and should be wrapped by their registry.
            await asyncio.sleep(0)
        return result
    except (TypeError, ValueError) as exc:
        return {
            "ok": False,
            "error": {
                "code": "INVALID_TOOL_ARGUMENTS",
                "message": str(exc),
            },
            "message": "工具参数无效，请根据错误信息修正参数后重试。",
        }


class AgentRuntime:
    """A small, bounded model → tool → model loop."""

    def __init__(
        self,
        *,
        adapter: ModelAdapter,
        tools: list[ToolDefinition],
        max_rounds: int = 8,
        max_tool_calls: int = 16,
    ) -> None:
        self.adapter = adapter
        self.tools = {item.name: item for item in tools}
        self.max_rounds = max_rounds
        self.max_tool_calls = max_tool_calls

    async def run(
        self,
        user_message: str,
        *,
        history: list[dict[str, Any]] | None = None,
        system_prompt: str | None = None,
        request_id: str | None = None,
        session_id: str | None = None,
        backend: str | None = None,
        comparison_id: str | None = None,
        initial_tool_call: ToolCall | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        request_id = request_id or f"run_{uuid.uuid4().hex}"
        sequence = 0

        def event(event_type: str, **payload: Any) -> dict[str, Any]:
            nonlocal sequence
            sequence += 1
            return {
                "protocol_version": PROTOCOL_VERSION,
                "type": event_type,
                "request_id": request_id,
                "session_id": session_id,
                "comparison_id": comparison_id,
                "backend": backend,
                "sequence": sequence,
                **payload,
            }

        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.extend(history or [])
        messages.append({"role": "user", "content": user_message})
        schemas = [item.openai_schema() for item in self.tools.values()]
        total_tool_calls = 0
        executed_signatures: set[tuple[str, str]] = set()
        full_content = ""

        yield event("run.started")

        if initial_tool_call is not None:
            tool = self.tools.get(initial_tool_call.name)
            if tool is None:
                raise RuntimeError(f"unknown tool: {initial_tool_call.name}")
            yield event(
                "tool.started",
                tool_call_id=initial_tool_call.id,
                tool_name=initial_tool_call.name,
                arguments=initial_tool_call.arguments,
            )
            result = await _execute_tool_handler(tool, initial_tool_call.arguments)
            result_text = (
                result
                if isinstance(result, str)
                else json.dumps(result, ensure_ascii=False, default=str)
            )
            messages.extend(
                [
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": initial_tool_call.id,
                                "type": "function",
                                "function": {
                                    "name": initial_tool_call.name,
                                    "arguments": json.dumps(
                                        initial_tool_call.arguments,
                                        ensure_ascii=False,
                                    ),
                                },
                            }
                        ],
                    },
                    {
                        "role": "tool",
                        "tool_call_id": initial_tool_call.id,
                        "name": initial_tool_call.name,
                        "content": result_text,
                    },
                ]
            )
            total_tool_calls = 1
            yield event(
                "tool.completed",
                tool_call_id=initial_tool_call.id,
                tool_name=initial_tool_call.name,
                arguments=initial_tool_call.arguments,
                result=result,
            )

        for round_index in range(1, self.max_rounds + 1):
            streamed_content = ""
            completed_turn: ModelTurn | None = None
            usage_event_seen = False
            # Reserve the last model turn for synthesis.  Once the tool budget
            # is exhausted, stop advertising tools instead of raising after a
            # long run and leaving the UI with an empty answer.
            turn_schemas = (
                []
                if round_index == self.max_rounds or total_tool_calls >= self.max_tool_calls
                else schemas
            )
            async for provider_event in self.adapter.stream_turn(messages, turn_schemas):
                kind = provider_event.get("kind")
                if kind == "content.delta":
                    text = str(provider_event.get("text") or "")
                    if text:
                        streamed_content += text
                        full_content += text
                        yield event("assistant.delta", content=text)
                elif kind == "usage.updated":
                    usage_event_seen = True
                    yield event("usage.updated", usage=provider_event.get("usage") or {})
                elif kind == "turn.completed":
                    turn = provider_event.get("turn")
                    if isinstance(turn, ModelTurn):
                        completed_turn = turn
                    # Capture finish_reason for truncation detection (P1-2).
                    _finish_reason = provider_event.get("finish_reason")

            if completed_turn is None:
                raise RuntimeError("model adapter ended without turn.completed")

            if completed_turn.usage and not usage_event_seen:
                yield event("usage.updated", usage=completed_turn.usage)

            if not completed_turn.tool_calls:
                if completed_turn.content and not streamed_content:
                    full_content += completed_turn.content
                    yield event("assistant.delta", content=completed_turn.content)
                yield event(
                    "run.completed",
                    content=full_content,
                    rounds=round_index,
                    tool_calls=total_tool_calls,
                    finish_reason=_finish_reason,
                )
                return

            assistant_message: dict[str, Any] = {
                "role": "assistant",
                "content": completed_turn.content or None,
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.name,
                            "arguments": json.dumps(call.arguments, ensure_ascii=False),
                        },
                    }
                    for call in completed_turn.tool_calls
                ],
            }
            # DeepSeek thinking models require reasoning_content to be echoed
            # during an active tool trajectory.  It is never emitted to clients.
            if completed_turn.reasoning_content:
                assistant_message["reasoning_content"] = completed_turn.reasoning_content
            messages.append(assistant_message)

            # P2-2: 并行执行同一轮的多个工具调用
            tool_calls_list = list(completed_turn.tool_calls)
            
            async def _execute_and_collect(call):
                """Execute a single tool call and return (call, result) tuple."""
                nonlocal total_tool_calls
                total_tool_calls += 1

                signature = (
                    call.name,
                    json.dumps(call.arguments, ensure_ascii=False, sort_keys=True),
                )
                is_duplicate = signature in executed_signatures
                executed_signatures.add(signature)

                tool = self.tools.get(call.name)
                
                if total_tool_calls > self.max_tool_calls:
                    result = {
                        "ok": False,
                        "error": "tool_budget_exhausted",
                        "message": "工具调用预算已用完，请依据已有结果直接完成回答。",
                    }
                elif is_duplicate:
                    result = {
                        "ok": False,
                        "error": "duplicate_tool_call_blocked",
                        "message": "相同查询已经执行，请使用上一条工具结果直接回答，不要再次调用。",
                    }
                elif tool is None:
                    result = {
                        "ok": False,
                        "error": f"unknown tool: {call.name}",
                    }
                else:
                    result = await _execute_tool_handler(tool, call.arguments)

                return call, result
            
            # First pass: yield all tool.started events sequentially
            for call in tool_calls_list:
                yield event(
                    "tool.started",
                    tool_call_id=call.id,
                    tool_name=call.name,
                    arguments=call.arguments,
                )
            
            # Second pass: execute all tools in parallel
            tasks = [_execute_and_collect(call) for call in tool_calls_list]
            parallel_results = await asyncio.gather(*tasks)
            
            # Third pass: yield tool.completed events and build messages in original order
            for call, result in parallel_results:
                result_text = (
                    result
                    if isinstance(result, str)
                    else json.dumps(result, ensure_ascii=False, default=str)
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": result_text,
                    }
                )
                yield event(
                    "tool.completed",
                    tool_call_id=call.id,
                    tool_name=call.name,
                    arguments=call.arguments,
                    result=result,
                )

        yield event(
            "run.completed",
            content=full_content,
            rounds=self.max_rounds,
            tool_calls=min(total_tool_calls, self.max_tool_calls),
            limit_reached=True,
            finish_reason=_finish_reason if "_finish_reason" in dir() else None,
        )


__all__ = [
    "PROTOCOL_VERSION",
    "AgentRuntime",
    "ModelAdapter",
    "ModelTurn",
    "ToolCall",
    "ToolDefinition",
]
