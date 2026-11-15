"""Lightweight model router for cost-saving chit-chat deflection."""

import os
import re
from typing import Any

from backend.model_adapter import OpenAIChatCompletionsAdapter


# Chit-chat keywords that can be answered by the small model directly.
_CHIT_CHAT_RE = re.compile(
    r"(你好|您好|嗨|hi|hello|你是谁|你是什么|天气|日期|时间|几点了|星期)",
    re.IGNORECASE,
)

# P2: Non-recipe query patterns (kitchen appliances, meta questions, non-cooking)
_NON_RECIPE_PATTERNS = [
    # Kitchen appliances / tools
    (re.compile(r"(空气炸锅|电饭煲|烤箱|微波炉|破壁机|豆浆机|榨汁机|绞肉机|电压力锅)"), "appliance"),
    # Meta questions about the system
    (re.compile(r"(知识图谱|收录.*菜|有多少道|统计|介绍一下.*图谱|你们.*能力|什么模型)"), "meta_question"),
    # Non-cooking domain
    (re.compile(r"(编程|代码|python|java|天气|新闻|股票|翻译|写邮件)"), "non_cooking"),
]


def _is_chit_chat(text: str) -> bool:
    return bool(_CHIT_CHAT_RE.match(text.strip()))


def classify_intent(text: str) -> str:
    """Classify user intent: chitchat / appliance / meta_question / non_cooking / recipe_query."""
    text_lower = text.lower()
    
    # Check chit-chat first
    if _is_chit_chat(text):
        return "chitchat"
    
    # Check non-recipe patterns
    for pattern, intent_type in _NON_RECIPE_PATTERNS:
        if pattern.search(text):
            return intent_type
    
    return "recipe_query"


def get_meta_answer(intent_type: str, user_text: str) -> str | None:
    """Return preset answers for meta/appliance/non-cooking queries."""
    if intent_type == "appliance":
        return f"{user_text.split('能')[0] if '能' in user_text else user_text.rstrip('怎么做')} 是厨房电器/厨具，不是菜品，无法提供菜谱。它主要用于烹饪辅助，建议您查询该电器的使用说明书。"
    elif intent_type == "meta_question":
        return "当前知识图谱收录了约 300+ 道中餐菜品，涵盖川菜、粤菜、湘菜等主要菜系。您可以直接询问具体菜名的做法。"
    elif intent_type == "non_cooking":
        return "抱歉，我专注于中餐烹饪领域，无法回答非烹饪相关的问题。如果您有关于菜谱、食材、烹饪技法的问题，我很乐意帮助！"
    return None


def get_small_model_adapter() -> OpenAIChatCompletionsAdapter | None:
    """Return a small-model adapter if LLM_SMALL_MODEL is configured; else None."""
    small_model = os.getenv("LLM_SMALL_MODEL", "").strip()
    if not small_model:
        return None
    provider = os.getenv("LLM_PROVIDER", "qwen").strip().lower()
    api_key = os.getenv("LLM_API_KEY", "").strip()
    base_url = os.getenv("LLM_BASE_URL", "").strip()
    if not all([provider, api_key, base_url]):
        return None
    return OpenAIChatCompletionsAdapter(
        provider=provider,
        model=small_model,
        api_key=api_key,
        base_url=base_url,
        temperature=0.0,
        max_tokens=int(os.getenv("LLM_MAX_TOKENS", "2048")),
        thinking_enabled=False,  # Small model never thinks.
    )


async def answer_with_small_model(
    user_text: str,
) -> dict[str, Any] | None:
    """Answer chit-chat with the small model. Returns None if no small model configured."""
    if not _is_chit_chat(user_text):
        return None
    adapter = get_small_model_adapter()
    if adapter is None:
        return None
    messages = [{"role": "user", "content": user_text}]
    content_parts: list[str] = []
    async for event in adapter.stream_turn(messages, []):
        if event.get("kind") == "content.delta":
            content_parts.append(event.get("text", ""))
        elif event.get("kind") == "turn.completed":
            turn = event.get("turn")
            if turn and turn.content:
                return {"content": turn.content, "usage": turn.usage}
    return {"content": "".join(content_parts), "usage": None}


# ============================================================================
# 本地模型路由逻辑（预留，未来启用时取消注释）
# ============================================================================
# def get_local_adapter(is_small: bool = False) -> Any:
#     """Return local model adapter if LLM_LOCAL_MODE=true; else None."""
#     from backend.model_adapter import LocalTransformersAdapter
#     
#     local_mode = os.getenv("LLM_LOCAL_MODE", "false").lower() in {"1", "true", "yes"}
#     if not local_mode:
#         return None
#     
#     runtime = os.getenv("LLM_LOCAL_RUNTIME", "ollama").strip().lower()
#     
#     # Ollama/LM Studio: reuse OpenAIChatCompletionsAdapter with local endpoint
#     if runtime in ("ollama", "lmstudio"):
#         base_url_map = {
#             "ollama": "http://localhost:11434/v1",
#             "lmstudio": "http://localhost:1234/v1",
#         }
#         model_key = "LLM_LOCAL_SMALL_MODEL_PATH" if is_small else "LLM_LOCAL_MODEL_PATH"
#         model_name = os.getenv(model_key, "").strip()
#         if not model_name:
#             return None
#         
#         return OpenAIChatCompletionsAdapter(
#             provider="openai_compatible",
#             model=model_name,
#             api_key="unused",  # Ollama doesn't need auth
#             base_url=os.getenv("LLM_BASE_URL_OVERRIDE", base_url_map.get(runtime)),
#             temperature=float(os.getenv("LLM_LOCAL_TEMPERATURE", "0.0")),
#             max_tokens=int(os.getenv("LLM_LOCAL_MAX_NEW_TOKENS", "2048")),
#             thinking_enabled=False,
#         )
#     
#     # Transformers: native Python inference
#     elif runtime == "transformers":
#         return LocalTransformersAdapter.from_env(is_small=is_small)
#     
#     return None
# 
# 
# async def answer_with_local_model(
#     user_text: str,
#     is_small: bool = False,
# ) -> dict[str, Any] | None:
#     """Answer using local model (Ollama/LM Studio/Transformers)."""
#     adapter = get_local_adapter(is_small=is_small)
#     if adapter is None:
#         return None
#     
#     messages = [{"role": "user", "content": user_text}]
#     content_parts: list[str] = []
#     async for event in adapter.stream_turn(messages, []):
#         if event.get("kind") == "content.delta":
#             content_parts.append(event.get("text", ""))
#         elif event.get("kind") == "turn.completed":
#             turn = event.get("turn")
#             if turn and turn.content:
#                 return {"content": turn.content, "usage": turn.usage}
#     return {"content": "".join(content_parts), "usage": None}
