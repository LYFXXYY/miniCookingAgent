"""OpenAI-compatible network model adapter for Qwen and DeepSeek."""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from typing import Any, AsyncIterator

from openai import AsyncOpenAI

from backend.agent_runtime import ModelTurn, ToolCall


@dataclass(frozen=True)
class ProviderProfile:
    name: str
    stream_usage: bool = True
    echo_reasoning_on_tool_turn: bool = False
    qwen_enable_thinking_parameter: bool = False
    deepseek_thinking_parameter: bool = False


PROVIDER_PROFILES = {
    "qwen": ProviderProfile(
        name="qwen",
        stream_usage=True,
        qwen_enable_thinking_parameter=True,
    ),
    "deepseek": ProviderProfile(
        name="deepseek",
        stream_usage=True,
        echo_reasoning_on_tool_turn=True,
        deepseek_thinking_parameter=True,
    ),
    "openai_compatible": ProviderProfile(name="openai_compatible"),
}


def _value(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _usage_dict(usage: Any) -> dict[str, int] | None:
    if usage is None:
        return None
    prompt = int(_value(usage, "prompt_tokens", 0) or 0)
    completion = int(_value(usage, "completion_tokens", 0) or 0)
    total = int(_value(usage, "total_tokens", prompt + completion) or 0)
    return {
        "input_tokens": prompt,
        "output_tokens": completion,
        "total_tokens": total,
    }


def _retryable(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if status == 429 or isinstance(status, int) and status >= 500:
        return True
    return exc.__class__.__name__ in {
        "APIConnectionError",
        "APITimeoutError",
        "RateLimitError",
        "InternalServerError",
    }


class OpenAIChatCompletionsAdapter:
    """Normalize native streamed tool calls from compatible providers."""

    def __init__(
        self,
        *,
        provider: str,
        model: str,
        client: Any | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2048,
        thinking_enabled: bool = False,
        max_retries: int = 2,
    ) -> None:
        normalized_provider = str(provider or "openai_compatible").strip().lower()
        self.profile = PROVIDER_PROFILES.get(
            normalized_provider,
            PROVIDER_PROFILES["openai_compatible"],
        )
        self.provider = normalized_provider
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.thinking_enabled = thinking_enabled
        self.max_retries = max(0, max_retries)
        self.client = client or AsyncOpenAI(
            api_key=api_key or os.getenv("LLM_API_KEY"),
            base_url=base_url or os.getenv("LLM_BASE_URL"),
        )

    @classmethod
    def from_env(cls) -> "OpenAIChatCompletionsAdapter":
        provider = os.getenv("LLM_PROVIDER", "qwen").strip().lower()
        model = os.getenv("LLM_MODEL", "").strip()
        api_key = os.getenv("LLM_API_KEY", "").strip()
        base_url = os.getenv("LLM_BASE_URL", "").strip()
        if not model:
            raise RuntimeError("LLM_MODEL is required")
        if not api_key:
            raise RuntimeError("LLM_API_KEY is required")
        if not base_url:
            raise RuntimeError("LLM_BASE_URL is required")
        return cls(
            provider=provider,
            model=model,
            api_key=api_key,
            base_url=base_url,
            temperature=float(os.getenv("LLM_TEMPERATURE", "0")),
            max_tokens=int(os.getenv("LLM_MAX_TOKENS", "2048")),
            thinking_enabled=os.getenv("LLM_THINKING_ENABLED", "false").lower()
            in {"1", "true", "yes", "on"},
            max_retries=int(os.getenv("LLM_MAX_RETRIES", "2")),
        )

    def _request_kwargs(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if self.profile.stream_usage:
            kwargs["stream_options"] = {"include_usage": True}
        if self.profile.qwen_enable_thinking_parameter:
            kwargs["extra_body"] = {"enable_thinking": self.thinking_enabled}
        if self.profile.deepseek_thinking_parameter:
            kwargs.setdefault("extra_body", {})["thinking"] = {
                "type": "enabled" if self.thinking_enabled else "disabled",
            }
        custom_thinking = os.getenv("LLM_THINKING_PARAM_JSON", "").strip()
        if custom_thinking:
            parsed = json.loads(custom_thinking)
            if not isinstance(parsed, dict):
                raise ValueError("LLM_THINKING_PARAM_JSON must be a JSON object")
            kwargs.setdefault("extra_body", {}).update(parsed)
        return kwargs

    async def stream_turn(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[dict[str, Any]]:
        kwargs = self._request_kwargs(messages, tools)
        attempt = 0
        while True:
            received_chunk = False
            try:
                stream = await self.client.chat.completions.create(**kwargs)
                content_parts: list[str] = []
                reasoning_parts: list[str] = []
                tool_parts: dict[int, dict[str, str]] = {}
                usage: dict[str, int] | None = None

                async for chunk in stream:
                    received_chunk = True
                    chunk_usage = _usage_dict(_value(chunk, "usage"))
                    if chunk_usage is not None:
                        usage = chunk_usage
                        yield {"kind": "usage.updated", "usage": usage}

                    choices = _value(chunk, "choices", []) or []
                    if not choices:
                        continue
                    delta = _value(choices[0], "delta")
                    if delta is None:
                        continue
                    content = _value(delta, "content")
                    if content:
                        text = str(content)
                        content_parts.append(text)
                        yield {"kind": "content.delta", "text": text}
                    reasoning = _value(delta, "reasoning_content")
                    if reasoning:
                        reasoning_parts.append(str(reasoning))

                    for raw_call in _value(delta, "tool_calls", []) or []:
                        index = int(_value(raw_call, "index", 0) or 0)
                        current = tool_parts.setdefault(
                            index,
                            {"id": "", "name": "", "arguments": ""},
                        )
                        call_id = _value(raw_call, "id")
                        if call_id:
                            current["id"] = str(call_id)
                        function = _value(raw_call, "function")
                        if function is not None:
                            name = _value(function, "name")
                            arguments = _value(function, "arguments")
                            if name:
                                current["name"] += str(name)
                            if arguments:
                                current["arguments"] += str(arguments)

                tool_calls: list[ToolCall] = []
                for index in sorted(tool_parts):
                    raw = tool_parts[index]
                    try:
                        arguments = json.loads(raw["arguments"] or "{}")
                    except json.JSONDecodeError as exc:
                        raise ValueError(
                            f"invalid JSON arguments for tool {raw['name']}: {exc}"
                        ) from exc
                    if not isinstance(arguments, dict):
                        raise ValueError(
                            f"tool arguments for {raw['name']} must be an object"
                        )
                    tool_calls.append(
                        ToolCall(
                            id=raw["id"] or f"call_{index}",
                            name=raw["name"],
                            arguments=arguments,
                        )
                    )

                # Extract finish_reason from the last chunk's first choice.
                finish_reason = None
                if choices:
                    finish_reason = _value(choices[0], "finish_reason")

                yield {
                    "kind": "turn.completed",
                    "turn": ModelTurn(
                        content="".join(content_parts),
                        tool_calls=tool_calls,
                        reasoning_content="".join(reasoning_parts),
                        usage=usage,
                    ),
                    "finish_reason": finish_reason,
                }
                return
            except Exception as exc:
                if received_chunk or attempt >= self.max_retries or not _retryable(exc):
                    raise
                await asyncio.sleep(0.25 * (2**attempt))
                attempt += 1


__all__ = [
    "OpenAIChatCompletionsAdapter",
    "PROVIDER_PROFILES",
    "ProviderProfile",
]

# ============================================================================
# 本地模型适配器（预留，未来启用时取消注释并安装 transformers + torch）
# ============================================================================
# from pathlib import Path
# import torch
# from transformers import AutoModelForCausalLM, AutoTokenizer
# 
# 
# class LocalTransformersAdapter:
#     """Native local model adapter using HuggingFace Transformers."""
# 
#     def __init__(
#         self,
#         *,
#         model_path: str,
#         device: str = "cuda",
#         temperature: float = 0.0,
#         max_new_tokens: int = 2048,
#     ) -> None:
#         self.model_path = Path(model_path)
#         self.device = torch.device(device if torch.cuda.is_available() else "cpu")
#         self.temperature = temperature
#         self.max_new_tokens = max_new_tokens
#         self.tokenizer = AutoTokenizer.from_pretrained(self.model_path, trust_remote_code=True)
#         self.model = AutoModelForCausalLM.from_pretrained(
#             self.model_path,
#             torch_dtype=torch.float16 if device == "cuda" else torch.float32,
#             device_map="auto" if device == "cuda" else None,
#             trust_remote_code=True,
#         ).to(self.device).eval()
# 
#     @classmethod
#     def from_env(cls, is_small: bool = False) -> "LocalTransformersAdapter | None":
#         """Create adapter from environment variables."""
#         local_mode = os.getenv("LLM_LOCAL_MODE", "false").lower() in {"1", "true", "yes"}
#         if not local_mode:
#             return None
#         
#         runtime = os.getenv("LLM_LOCAL_RUNTIME", "ollama").strip().lower()
#         if runtime != "transformers":
#             return None
#         
#         model_path = os.getenv("LLM_LOCAL_SMALL_MODEL_PATH" if is_small else "LLM_LOCAL_MODEL_PATH", "").strip()
#         if not model_path:
#             raise RuntimeError("LLM_LOCAL_MODEL_PATH is required when LLM_LOCAL_MODE=true and runtime=transformers")
#         
#         return cls(
#             model_path=model_path,
#             device=os.getenv("LLM_LOCAL_DEVICE", "cuda"),
#             temperature=float(os.getenv("LLM_LOCAL_TEMPERATURE", "0.0")),
#             max_new_tokens=int(os.getenv("LLM_LOCAL_MAX_NEW_TOKENS", "2048")),
#         )
# 
#     async def stream_turn(
#         self,
#         messages: list[dict[str, Any]],
#         tools: list[dict[str, Any]],
#     ) -> AsyncIterator[dict[str, Any]]:
#         """Stream generation from local model (simplified, no tool support yet)."""
#         # Convert messages to prompt text
#         prompt_text = self.tokenizer.apply_chat_template(
#             messages, tokenize=False, add_generation_prompt=True
#         )
#         
#         inputs = self.tokenizer(prompt_text, return_tensors="pt").to(self.device)
#         
#         with torch.no_grad():
#             outputs = self.model.generate(
#                 **inputs,
#                 max_new_tokens=self.max_new_tokens,
#                 temperature=self.temperature if self.temperature > 0 else None,
#                 do_sample=self.temperature > 0,
#                 pad_token_id=self.tokenizer.eos_token_id,
#             )
#         
#         generated_ids = outputs[0][inputs.input_ids.shape[1]:]
#         generated_text = self.tokenizer.decode(generated_ids, skip_special_tokens=True)
#         
#         # Simulate streaming by yielding character chunks
#         chunk_size = 8
#         for i in range(0, len(generated_text), chunk_size):
#             chunk = generated_text[i:i+chunk_size]
#             yield {"kind": "content.delta", "text": chunk}
#         
#         yield {
#             "kind": "turn.completed",
#             "turn": ModelTurn(
#                 content=generated_text,
#                 tool_calls=[],  # Local model doesn't support tools yet
#                 reasoning_content="",
#                 usage={"input_tokens": inputs.input_ids.shape[1], "output_tokens": len(generated_ids), "total_tokens": inputs.input_ids.shape[1] + len(generated_ids)},
#             ),
#             "finish_reason": "stop",
#         }
