import asyncio
from types import SimpleNamespace


def test_agent_executes_native_tool_call_and_emits_versioned_events():
    from backend.agent_runtime import AgentRuntime, ModelTurn, ToolCall, ToolDefinition

    class FakeAdapter:
        def __init__(self):
            self.calls = 0

        async def stream_turn(self, messages, tools):
            self.calls += 1
            if self.calls == 1:
                yield {
                    "kind": "turn.completed",
                    "turn": ModelTurn(
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="call_1",
                                name="search_recipes",
                                arguments={"dish": "番茄炒蛋", "field": "fire"},
                            )
                        ],
                    ),
                }
                return

            assert messages[-1]["role"] == "tool"
            assert messages[-1]["tool_call_id"] == "call_1"
            assert "中火" in messages[-1]["content"]
            yield {"kind": "content.delta", "text": "番茄炒蛋建议中火快炒。"}
            yield {
                "kind": "turn.completed",
                "turn": ModelTurn(content="番茄炒蛋建议中火快炒。"),
            }

    async def search_recipes(arguments):
        assert arguments == {"dish": "番茄炒蛋", "field": "fire"}
        return {"ok": True, "dish": "番茄炒蛋", "fire": "中火"}

    runtime = AgentRuntime(
        adapter=FakeAdapter(),
        tools=[
            ToolDefinition(
                name="search_recipes",
                description="查询菜谱",
                parameters={"type": "object"},
                handler=search_recipes,
            )
        ],
    )

    async def collect():
        return [event async for event in runtime.run("番茄炒蛋用什么火？")]

    events = asyncio.run(collect())
    event_types = [event["type"] for event in events]
    assert event_types == [
        "run.started",
        "tool.started",
        "tool.completed",
        "assistant.delta",
        "run.completed",
    ]
    assert all(event["protocol_version"] == 2 for event in events)
    assert events[-1]["content"] == "番茄炒蛋建议中火快炒。"


def test_openai_adapter_assembles_streamed_native_tool_calls():
    from backend.model_adapter import OpenAIChatCompletionsAdapter

    def chunk(*, delta=None, usage=None, finish_reason=None):
        choices = []
        if delta is not None:
            choices = [SimpleNamespace(delta=delta, finish_reason=finish_reason)]
        return SimpleNamespace(choices=choices, usage=usage)

    tool_delta_1 = SimpleNamespace(
        index=0,
        id="call_native",
        function=SimpleNamespace(name="search_recipes", arguments='{"dish":"番'),
    )
    tool_delta_2 = SimpleNamespace(
        index=0,
        id=None,
        function=SimpleNamespace(name=None, arguments='茄炒蛋","field":"fire"}'),
    )
    chunks = [
        chunk(delta=SimpleNamespace(content=None, reasoning_content="先检索", tool_calls=[tool_delta_1])),
        chunk(delta=SimpleNamespace(content=None, reasoning_content="菜谱", tool_calls=[tool_delta_2])),
        chunk(
            delta=SimpleNamespace(content=None, reasoning_content=None, tool_calls=None),
            finish_reason="tool_calls",
        ),
        chunk(usage=SimpleNamespace(prompt_tokens=20, completion_tokens=8, total_tokens=28)),
    ]

    class FakeStream:
        def __init__(self, items):
            self.items = items

        def __aiter__(self):
            self.iterator = iter(self.items)
            return self

        async def __anext__(self):
            try:
                return next(self.iterator)
            except StopIteration:
                raise StopAsyncIteration

    class FakeCompletions:
        def __init__(self):
            self.kwargs = None

        async def create(self, **kwargs):
            self.kwargs = kwargs
            return FakeStream(chunks)

    completions = FakeCompletions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    adapter = OpenAIChatCompletionsAdapter(
        client=client,
        provider="deepseek",
        model="deepseek-chat",
    )

    async def collect():
        return [
            event
            async for event in adapter.stream_turn(
                [{"role": "user", "content": "番茄炒蛋用什么火？"}],
                [{"type": "function", "function": {"name": "search_recipes", "parameters": {}}}],
            )
        ]

    events = asyncio.run(collect())
    turn = events[-1]["turn"]
    assert completions.kwargs["stream"] is True
    assert completions.kwargs["tools"][0]["function"]["name"] == "search_recipes"
    assert turn.tool_calls[0].id == "call_native"
    assert turn.tool_calls[0].arguments == {"dish": "番茄炒蛋", "field": "fire"}
    assert turn.reasoning_content == "先检索菜谱"
    assert turn.usage == {"input_tokens": 20, "output_tokens": 8, "total_tokens": 28}


def test_runtime_does_not_emit_provider_usage_twice():
    from backend.agent_runtime import AgentRuntime, ModelTurn

    usage = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}

    class FakeAdapter:
        async def stream_turn(self, messages, tools):
            yield {"kind": "usage.updated", "usage": usage}
            yield {"kind": "turn.completed", "turn": ModelTurn(content="完成", usage=usage)}

    async def collect():
        runtime = AgentRuntime(adapter=FakeAdapter(), tools=[])
        return [event async for event in runtime.run("你好")]

    events = asyncio.run(collect())
    usage_events = [event for event in events if event["type"] == "usage.updated"]
    assert [event["usage"] for event in usage_events] == [usage]


def test_runtime_reserves_last_round_for_answer_synthesis():
    from backend.agent_runtime import AgentRuntime, ModelTurn, ToolCall, ToolDefinition

    class RepeatingAdapter:
        def __init__(self):
            self.round = 0

        async def stream_turn(self, messages, tools):
            self.round += 1
            if self.round == 1:
                assert tools
                yield {
                    "kind": "turn.completed",
                    "turn": ModelTurn(
                        tool_calls=[ToolCall(id="call_1", name="search_recipes", arguments={})]
                    ),
                }
                return
            assert tools == []
            yield {"kind": "turn.completed", "turn": ModelTurn(content="根据已有证据完成回答。")}

    runtime = AgentRuntime(
        adapter=RepeatingAdapter(),
        tools=[ToolDefinition("search_recipes", "查询", {"type": "object"}, lambda _: {"ok": True})],
        max_rounds=2,
    )

    async def collect():
        return [event async for event in runtime.run("查询")]

    events = asyncio.run(collect())
    assert events[-1]["type"] == "run.completed"
    assert events[-1]["content"] == "根据已有证据完成回答。"


def test_runtime_returns_invalid_tool_arguments_to_model_for_recovery():
    from backend.agent_runtime import AgentRuntime, ModelTurn, ToolCall, ToolDefinition

    class CorrectingAdapter:
        def __init__(self):
            self.calls = 0

        async def stream_turn(self, messages, tools):
            self.calls += 1
            if self.calls == 1:
                yield {
                    "kind": "turn.completed",
                    "turn": ModelTurn(
                        tool_calls=[
                            ToolCall(
                                id="bad_call",
                                name="search_recipes",
                                arguments={"mode": "dish", "field": "count"},
                            )
                        ]
                    ),
                }
                return
            assert messages[-1]["role"] == "tool"
            assert "INVALID_TOOL_ARGUMENTS" in messages[-1]["content"]
            yield {
                "kind": "turn.completed",
                "turn": ModelTurn(content="工具参数无效，我已改用统计模式。"),
            }

    async def invalid_handler(_arguments):
        raise ValueError("dish mode requires dish")

    runtime = AgentRuntime(
        adapter=CorrectingAdapter(),
        tools=[
            ToolDefinition(
                "search_recipes",
                "查询",
                {"type": "object"},
                invalid_handler,
            )
        ],
    )

    async def collect():
        return [event async for event in runtime.run("菜谱库有多少道菜？")]

    events = asyncio.run(collect())
    completed = next(event for event in events if event["type"] == "tool.completed")
    assert completed["result"]["error"]["code"] == "INVALID_TOOL_ARGUMENTS"
    assert events[-1]["type"] == "run.completed"
    assert events[-1]["content"] == "工具参数无效，我已改用统计模式。"
