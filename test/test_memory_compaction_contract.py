import asyncio


def test_level_two_compaction_preserves_structured_state_and_drops_reasoning():
    from backend.conversation_memory import MemoryCompactor

    messages = []
    for index in range(12):
        messages.append({"role": "user", "content": f"问题 {index}"})
        messages.append(
            {
                "role": "assistant",
                "content": f"回答 {index}",
                "reasoning_content": "不应进入记忆的推理",
            }
        )
    state = {
        "backend": "kg",
        "current_recipe": {"name": "辣椒炒肉", "recipe_id": "dish_1"},
        "pending_card": {"prompt_id": "prompt_1", "consumed": False},
    }
    calls = []

    async def summarize(payload):
        calls.append(payload)
        return {
            "current_topic": "辣椒炒肉的火力",
            "confirmed_facts": ["当前菜品是辣椒炒肉"],
            "open_questions": [],
        }

    result = asyncio.run(
        MemoryCompactor().compact(
            messages=messages,
            state=state,
            current_tokens=750,
            max_context_tokens=1000,
            summarizer=summarize,
        )
    )

    assert result.level == 2
    assert result.state == state
    assert result.summary["current_topic"] == "辣椒炒肉的火力"
    assert len(result.messages) == 8
    assert calls[0]["state"]["pending_card"]["prompt_id"] == "prompt_1"
    assert all("reasoning_content" not in message for message in result.messages)
