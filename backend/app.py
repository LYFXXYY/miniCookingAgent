"""MiniCookingAgent network-API application."""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import traceback
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from starlette.staticfiles import StaticFiles

from backend import auth_service
from backend.agent_runtime import AgentRuntime, ToolCall
from backend.asr_service import handle_asr_websocket
from backend.card_service import CardStore
from backend.chat_persistence import (
    delete_comparisons,
    export_comparison_csv,
    init_db as init_chat_db,
    list_comparison_rows,
    runtime_db_path,
    upsert_comparison_result,
)
from backend.conversation_memory import MemoryCompactor, empty_session_state
from backend.memory_store import (
    add_message,
    create_session,
    delete_session,
    get_messages,
    get_recipe_context,
    get_session,
    list_sessions,
    session_owner,
    update_recipe_context,
    update_session_title,
)
from backend.model_adapter import OpenAIChatCompletionsAdapter
from backend.model_router import (
    answer_with_small_model,
    classify_intent,
    get_meta_answer,
)
from backend.rag_stub import router as rag_router
from backend.retrieval_context import request_retrieval_context
from backend.retrieval_observability import (
    comparison_metrics_from_trace,
    retrieval_backend_status,
)
from backend.schemas import (
    AuthRequest,
    AuthResponse,
    ChatRequest,
    ComparisonExportRequest,
    UserInfo,
)
from backend.token_usage_tracker import estimate_text_tokens
from backend.tool_registry import build_agent_tools


PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")
ERROR_LOG = PROJECT_ROOT / "backend-error.log"
SYSTEM_PROMPT = """你是严谨的中餐烹饪助手。
需要菜谱事实时必须调用 search_recipes，并严格依据工具证据回答；不得虚构菜名、食材、步骤、火力、时间或来源。
当前检索后端由服务端绑定，你不能切换后端。只有工具列表中出现 web_search 时才允许联网。
多候选结果应说明需要用户选择，不要擅自把候选当成已选择菜品。
用户明确写出新菜名时逐字保留完整菜名和烹饪限定词，不得缩短或替换成相似菜。
强指代追问应使用 session_memory.current_recipe；只有一个 recent_candidates 时可继承它，多个候选时必须等待用户选择。
同一组工具参数得到结果后禁止重复调用；应直接依据已有证据完成回答。
回答使用清晰、自然的中文，不展示内部推理过程。"""

_adapter: OpenAIChatCompletionsAdapter | None = None
_compactor = MemoryCompactor()
_card_store: CardStore | None = None


def _get_adapter() -> OpenAIChatCompletionsAdapter:
    global _adapter
    if _adapter is None:
        _adapter = OpenAIChatCompletionsAdapter.from_env()
    return _adapter


def _get_card_store() -> CardStore:
    global _card_store
    if _card_store is None:
        # Single-source the runtime database path so tests can redirect it.
        _card_store = CardStore(runtime_db_path())
    return _card_store


def _sse(event: dict[str, Any] | str) -> str:
    payload = event if isinstance(event, str) else json.dumps(event, ensure_ascii=False, default=str)
    return f"data: {payload}\n\n"


def _model_history(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    history: list[dict[str, Any]] = []
    for message in messages:
        role = "user" if message.get("type") == "human" else "assistant"
        content = str(message.get("content") or "").strip()
        if content:
            history.append({"role": role, "content": content})
    return history


def _extract_candidates(result: Any) -> list[dict[str, Any]]:
    if not isinstance(result, dict):
        return []
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    raw = data.get("candidates") if isinstance(data.get("candidates"), list) else []
    output: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("dish_name") or item.get("name") or "").strip()
        source_id = str(item.get("cook_id") or item.get("recipe_id") or name).strip()
        identity = (name, source_id)
        if not name or identity in seen:
            continue
        seen.add(identity)
        output.append(
            {
                "source_id": source_id,
                "dish_name": name,
                "cook_id": item.get("cook_id"),
                "score": item.get("score"),
                "cuisine": item.get("cuisine"),
                "technique": item.get("technique"),
                "matched_constraints": item.get("matched_constraints"),
            }
        )
    return output


def _update_structured_state(
    state: dict[str, Any],
    *,
    arguments: dict[str, Any],
    result: Any,
    candidates: list[dict[str, Any]],
    prompt: dict[str, Any] | None,
) -> dict[str, Any]:
    next_state = {**empty_session_state(backend=str(state.get("backend") or "kg")), **state}
    next_state["last_retrieval"] = {
        "arguments": arguments,
        "source": result.get("source") if isinstance(result, dict) else None,
        "ok": bool(result.get("ok")) if isinstance(result, dict) else False,
    }
    if candidates:
        next_state["recent_candidates"] = candidates
        next_state["pending_card"] = prompt
    mode = str(arguments.get("mode") or "")
    dish = str(arguments.get("dish") or "").strip()
    if mode == "dish" and dish and isinstance(result, dict) and result.get("ok") is True:
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        meta = result.get("meta") if isinstance(result.get("meta"), dict) else {}
        evidence = meta.get("evidence") if isinstance(meta.get("evidence"), dict) else {}
        next_state["current_recipe"] = {
            "name": str(data.get("dish_name") or dish),
            "recipe_id": str(data.get("cook_id") or dish),
            "source": result.get("source"),
            "evidence_ids": list(evidence.get("chunk_ids") or []),
        }
        next_state["recent_candidates"] = []
        next_state["pending_card"] = None
    return next_state


def _merge_usage(total: dict[str, int], usage: dict[str, Any]) -> dict[str, int]:
    for target, source in (
        ("input_tokens", "input_tokens"),
        ("output_tokens", "output_tokens"),
        ("total_tokens", "total_tokens"),
    ):
        total[target] = int(total.get(target, 0)) + int(usage.get(source) or 0)
    return total


async def _summarize_with_main_model(payload: dict[str, Any]) -> dict[str, Any]:
    messages = [
        {
            "role": "system",
            "content": (
                "将会话压缩为严格 JSON 对象，只保留已确认事实、当前菜品、用户偏好、"
                "未解决问题和证据 ID。不得输出推理过程或 Markdown。"
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, default=str)},
    ]
    content = ""
    async for event in _get_adapter().stream_turn(messages, []):
        if event.get("kind") == "content.delta":
            content += str(event.get("text") or "")
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip(), flags=re.I)
    result = json.loads(cleaned)
    if not isinstance(result, dict):
        raise ValueError("compaction summary must be an object")
    return result


def _cors_origins() -> list[str]:
    """Explicit origin list only; a wildcard combined with credentials is never emitted."""
    configured = [
        item.strip().rstrip("/")
        for item in os.getenv("ALLOWED_ORIGINS", "").split(",")
        if item.strip()
    ]
    return configured or ["http://localhost:5173", "http://127.0.0.1:5173"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_chat_db()
    auth_service.init_auth_store()
    _get_card_store()
    yield


app = FastAPI(title="MiniCookingAgent-Dev", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(rag_router)


def _get_token_from_header(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "")
    return auth[7:] if auth.startswith("Bearer ") else None


def require_user(request: Request) -> dict[str, str]:
    """FastAPI dependency: every business endpoint needs a valid signed token."""
    token = _get_token_from_header(request) or request.query_params.get("token")
    if not token:
        raise HTTPException(status_code=401, detail="未登录")
    try:
        return auth_service.decode_token(token)
    except auth_service.AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@app.websocket("/asr/ws")
async def asr_websocket(websocket: WebSocket, client_id: str = "", token: str = ""):
    try:
        auth_service.decode_token(token)
    except auth_service.AuthError:
        # Reject during the handshake instead of accepting and then closing.
        await websocket.close(code=4401)
        return
    await handle_asr_websocket(websocket, client_id)


@app.post("/auth/login", response_model=AuthResponse)
async def login(body: AuthRequest, request: Request):
    client_host = request.client.host if request.client else ""
    try:
        user = auth_service.authenticate(body.username, body.password, client_host=client_host)
    except auth_service.AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    issued = auth_service.issue_token(user["username"], user["role"])
    return AuthResponse(access_token=issued["access_token"], username=user["username"], role=user["role"])


@app.post("/auth/register", response_model=AuthResponse)
async def register(body: AuthRequest):
    try:
        user = auth_service.register_user(
            body.username, body.password, role=body.role, admin_code=body.admin_code
        )
    except auth_service.AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    issued = auth_service.issue_token(user["username"], user["role"])
    return AuthResponse(access_token=issued["access_token"], username=user["username"], role=user["role"])


@app.get("/auth/me", response_model=UserInfo)
async def me(user: dict[str, str] = Depends(require_user)):
    return UserInfo(username=user["username"], role=user["role"])


@app.get("/sessions")
async def get_sessions(
    retrieval_backend: str | None = None,
    user: dict[str, str] = Depends(require_user),
):
    if retrieval_backend not in {None, "kg", "excel_hybrid"}:
        raise HTTPException(status_code=422, detail="不支持的检索模式")
    return {"sessions": list_sessions(retrieval_backend, owner=user["username"])}


@app.get("/sessions/{session_id}")
async def get_session_detail(session_id: str, user: dict[str, str] = Depends(require_user)):
    if not get_session(session_id) or session_owner(session_id) != user["username"]:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"messages": get_messages(session_id)}


@app.delete("/sessions/{session_id}")
async def remove_session(session_id: str, user: dict[str, str] = Depends(require_user)):
    if not get_session(session_id) or session_owner(session_id) != user["username"]:
        raise HTTPException(status_code=404, detail="会话不存在")
    if delete_session(session_id):
        return {"message": "会话已删除"}
    raise HTTPException(status_code=404, detail="会话不存在")


@app.post("/chat/stream")
async def chat_stream(body: ChatRequest, user: dict[str, str] = Depends(require_user)):
    session = get_session(body.session_id)
    if not session:
        create_session(
            body.session_id,
            retrieval_backend=body.retrieval_backend,
            owner=user["username"],
        )
        update_session_title(body.session_id, body.message[:20])
    elif session_owner(body.session_id) != user["username"]:
        # Do not distinguish "missing" from "someone else's" for enumeration safety.
        raise HTTPException(status_code=404, detail="会话不存在")
    elif session.get("retrieval_backend", "kg") != body.retrieval_backend:
        raise HTTPException(status_code=409, detail="该会话属于另一种检索模式，请新建会话。")

    prior_messages = get_messages(body.session_id)
    add_message(body.session_id, "human", body.message)
    comparison_id = body.comparison_id or f"cmp_{uuid.uuid4().hex}"
    request_id = f"run_{uuid.uuid4().hex}"
    effective_web_fallback = body.allow_web_fallback and os.getenv(
        "ALLOW_WEB_FALLBACK", "false"
    ).lower() in {"1", "true", "yes", "on"}

    # P2: 前置意图分类器 - 拦截非菜谱查询，避免进入 Agent loop
    intent = classify_intent(body.message)
    if intent in ("appliance", "meta_question", "non_cooking"):
        meta_answer = get_meta_answer(intent, body.message)
        if meta_answer:
            add_message(body.session_id, "assistant", meta_answer)
            status_info = retrieval_backend_status()[body.retrieval_backend]
            upsert_comparison_result(
                comparison_id=comparison_id,
                retrieval_backend=body.retrieval_backend,
                question=body.message,
                answer=meta_answer,
                session_id=body.session_id,
                total_latency_ms=0,
                retrieval_latency_ms=0,
                allow_web_fallback=False,
                status="completed",
                model_provider="local_rules",
                model_name="intent_classifier",
                temperature=0,
                tool_rounds=0,
                compaction_level=0,
                input_tokens=estimate_text_tokens(body.message),
                output_tokens=estimate_text_tokens(meta_answer),
                total_tokens=estimate_text_tokens(body.message) + estimate_text_tokens(meta_answer),
                token_source="mixed",
                hits=[],
                data_version=status_info.get("data_version"),
                retrieval_config_version=status_info.get("retrieval_config_version"),
            )
            async def meta_stream():
                yield _sse({
                    "type": "run.started",
                    "request_id": request_id,
                    "session_id": body.session_id,
                    "comparison_id": comparison_id,
                    "backend": body.retrieval_backend,
                })
                for char in meta_answer:
                    yield _sse({"type": "assistant.delta", "content": char})
                yield _sse({
                    "type": "run.completed",
                    "content": meta_answer,
                    "rounds": 0,
                    "tool_calls": 0,
                    "usage": {
                        "input_tokens": estimate_text_tokens(body.message),
                        "output_tokens": estimate_text_tokens(meta_answer),
                        "total_tokens": estimate_text_tokens(body.message) + estimate_text_tokens(meta_answer),
                    },
                    "model_provider": "local_rules",
                    "model_name": "intent_classifier",
                })
            return StreamingResponse(meta_stream(), media_type="text/event-stream")

    # P2: 闲聊分流到小模型
    small_answer = await answer_with_small_model(body.message)
    if small_answer:
        add_message(body.session_id, "assistant", small_answer["content"])
        status_info = retrieval_backend_status()[body.retrieval_backend]
        usage = small_answer.get("usage") or {}
        upsert_comparison_result(
            comparison_id=comparison_id,
            retrieval_backend=body.retrieval_backend,
            question=body.message,
            answer=small_answer["content"],
            session_id=body.session_id,
            total_latency_ms=0,
            retrieval_latency_ms=0,
            allow_web_fallback=False,
            status="completed",
            model_provider=os.getenv("LLM_PROVIDER", "qwen"),
            model_name=os.getenv("LLM_SMALL_MODEL", ""),
            temperature=0,
            tool_rounds=0,
            compaction_level=0,
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            total_tokens=usage.get("total_tokens"),
            token_source="provider",
            hits=[],
            data_version=status_info.get("data_version"),
            retrieval_config_version=status_info.get("retrieval_config_version"),
        )
        async def small_stream():
            yield _sse({
                "type": "run.started",
                "request_id": request_id,
                "session_id": body.session_id,
                "comparison_id": comparison_id,
                "backend": body.retrieval_backend,
            })
            for char in small_answer["content"]:
                yield _sse({"type": "assistant.delta", "content": char})
            yield _sse({
                "type": "run.completed",
                "content": small_answer["content"],
                "rounds": 0,
                "tool_calls": 0,
                "usage": small_answer.get("usage"),
                "model_provider": os.getenv("LLM_PROVIDER", "qwen"),
                "model_name": os.getenv("LLM_SMALL_MODEL", ""),
            })
        return StreamingResponse(small_stream(), media_type="text/event-stream")

    async def event_generator():
        full_response = ""
        usage_total: dict[str, int] = {}
        trace: dict[str, Any] = {"tool_calls": []}
        tool_rounds = 0
        started_at = time.perf_counter()
        state = {
            **empty_session_state(backend=body.retrieval_backend),
            **get_recipe_context(body.session_id),
            "backend": body.retrieval_backend,
        }
        history = _model_history(prior_messages)
        max_context = int(os.getenv("MAX_MODEL_LEN", "32768"))
        current_tokens = estimate_text_tokens(
            SYSTEM_PROMPT
            + json.dumps(history, ensure_ascii=False, default=str)
            + json.dumps(state, ensure_ascii=False, default=str)
            + body.message
        )
        compaction = await _compactor.compact(
            messages=history,
            state=state,
            current_tokens=current_tokens,
            max_context_tokens=max_context,
            summarizer=_summarize_with_main_model,
            previous_summary=state.get("compaction_summary") if isinstance(state.get("compaction_summary"), dict) else None,
        )
        history = compaction.messages
        state = {
            **compaction.state,
            "compaction_summary": compaction.summary,
            "compaction_level": compaction.level,
        }
        if compaction.level:
            yield _sse(
                {
                    "protocol_version": 2,
                    "type": "compact.completed",
                    "request_id": request_id,
                    "session_id": body.session_id,
                    "comparison_id": comparison_id,
                    "backend": body.retrieval_backend,
                    "sequence": 0,
                    "level": compaction.level,
                    "fallback_used": compaction.fallback_used,
                }
            )

        memory_block = json.dumps(
            {"state": state, "summary": compaction.summary},
            ensure_ascii=False,
            default=str,
        )
        system_prompt = f"{SYSTEM_PROMPT}\n\n<session_memory>{memory_block}</session_memory>"
        initial_tool_call: ToolCall | None = None
        if body.candidate_id:
            if not body.choice_prompt_id:
                raise ValueError("candidate_id requires choice_prompt_id")
            selected = _get_card_store().consume(
                prompt_id=body.choice_prompt_id,
                candidate_id=body.candidate_id,
                session_id=body.session_id,
                backend=body.retrieval_backend,
            )
            initial_tool_call = ToolCall(
                id=f"selected_{uuid.uuid4().hex[:12]}",
                name="search_recipes",
                arguments={
                    "mode": "dish",
                    "dish": selected["dish_name"],
                    "field": "full_recipe",
                    "show_all": True,
                },
            )

        comparison_saved = False

        def finalize(status: str) -> dict[str, Any]:
            nonlocal comparison_saved
            if comparison_saved:
                return trace
            trace["token_usage"] = {**usage_total, "source": "provider", "final": True}
            metrics = comparison_metrics_from_trace(trace, backend=body.retrieval_backend)
            total_latency = round((time.perf_counter() - started_at) * 1000, 2)
            status_info = retrieval_backend_status()[body.retrieval_backend]
            metrics["data_version"] = status_info.get("data_version")
            if metrics.get("input_tokens") is None:
                metrics["input_tokens"] = estimate_text_tokens(
                    json.dumps(history, ensure_ascii=False, default=str) + body.message
                )
                metrics["token_source"] = "mixed"
            if metrics.get("output_tokens") is None:
                metrics["output_tokens"] = estimate_text_tokens(full_response)
                metrics["token_source"] = "mixed"
            if metrics.get("total_tokens") is None:
                metrics["total_tokens"] = int(metrics["input_tokens"] or 0) + int(metrics["output_tokens"] or 0)
            trace.update(
                {
                    "retrieval_backend": body.retrieval_backend,
                    "comparison_id": comparison_id,
                    "allow_web_fallback": effective_web_fallback,
                    "total_latency_ms": total_latency,
                    "comparison_status": status,
                    "model_provider": os.getenv("LLM_PROVIDER", "qwen"),
                    "model_name": os.getenv("LLM_MODEL", ""),
                    "compaction_level": compaction.level,
                    **metrics,
                }
            )
            upsert_comparison_result(
                comparison_id=comparison_id,
                retrieval_backend=body.retrieval_backend,
                question=body.message,
                answer=full_response,
                session_id=body.session_id,
                total_latency_ms=total_latency,
                allow_web_fallback=effective_web_fallback,
                status=status,
                model_provider=os.getenv("LLM_PROVIDER", "qwen"),
                model_name=os.getenv("LLM_MODEL", ""),
                temperature=float(os.getenv("LLM_TEMPERATURE", "0")),
                tool_rounds=tool_rounds,
                compaction_level=compaction.level,
                **metrics,
            )
            comparison_saved = True
            return trace

        try:
            with request_retrieval_context(
                body.retrieval_backend,
                allow_web_fallback=effective_web_fallback,
            ):
                runtime = AgentRuntime(
                    adapter=_get_adapter(),
                    tools=build_agent_tools(),
                    max_rounds=int(os.getenv("MAX_TOOL_TURNS", "8")),
                    max_tool_calls=int(os.getenv("MAX_TOTAL_TOOL_CALLS", "16")),
                )
                async for event in runtime.run(
                    body.message,
                    history=history,
                    system_prompt=system_prompt,
                    request_id=request_id,
                    session_id=body.session_id,
                    backend=body.retrieval_backend,
                    comparison_id=comparison_id,
                    initial_tool_call=initial_tool_call,
                ):
                    event_type = event.get("type")
                    if event_type == "assistant.delta":
                        full_response += str(event.get("content") or "")
                    elif event_type == "usage.updated":
                        _merge_usage(usage_total, event.get("usage") or {})
                    elif event_type == "tool.completed":
                        result = event.get("result")
                        arguments = event.get("arguments") if isinstance(event.get("arguments"), dict) else {}
                        trace["tool_calls"].append(
                            {
                                "tool_name": event.get("tool_name"),
                                "args": arguments,
                                "result": result,
                                "output_preview": json.dumps(result, ensure_ascii=False, default=str)[:800],
                            }
                        )
                        candidates = _extract_candidates(result)
                        prompt = None
                        if len(candidates) > 1:
                            prompt = _get_card_store().create_prompt(
                                session_id=body.session_id,
                                backend=body.retrieval_backend,
                                question="找到多道候选菜，请选择一道查看完整做法。",
                                candidates=candidates,
                            )
                            trace["choice_prompt"] = prompt
                            yield _sse({**event, "type": "card.created", "card": prompt})
                        state = _update_structured_state(
                            state,
                            arguments=arguments,
                            result=result,
                            candidates=candidates,
                            prompt=prompt,
                        )
                    elif event_type == "run.completed":
                        tool_rounds = int(event.get("rounds") or 0)
                        event.update(
                            {
                                "usage": usage_total,
                                "model_provider": os.getenv("LLM_PROVIDER", "qwen"),
                                "model_name": os.getenv("LLM_MODEL", ""),
                                "compaction_level": compaction.level,
                            }
                        )
                    yield _sse(event)

            update_recipe_context(body.session_id, state)
            final_trace = finalize("completed")
            if full_response:
                add_message(body.session_id, "ai", full_response, rag_trace=final_trace)
            yield _sse("[DONE]")
        except asyncio.CancelledError:
            finalize("cancelled")
            raise
        except Exception as exc:
            error_text = traceback.format_exc()
            ERROR_LOG.write_text(error_text, encoding="utf-8")
            if full_response:
                add_message(body.session_id, "ai", full_response, rag_trace=finalize("error"))
            yield _sse(
                {
                    "protocol_version": 2,
                    "type": "run.error",
                    "request_id": request_id,
                    "session_id": body.session_id,
                    "comparison_id": comparison_id,
                    "backend": body.retrieval_backend,
                    "sequence": 999999,
                    "code": "AGENT_RUN_FAILED",
                    "message": str(exc),
                }
            )
            yield _sse("[DONE]")

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/retrieval/status")
async def get_retrieval_status():
    """Open on purpose: deploy.sh and start_docker.sh poll it as a readiness probe.

    It only exposes version identifiers and readiness flags, never credentials.
    """
    return {"backends": retrieval_backend_status()}


@app.get("/health/model")
async def model_health():
    """Open on purpose: deployment readiness check reads `configured` and `missing`."""
    required = ["LLM_PROVIDER", "LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY"]
    missing = [name for name in required if not os.getenv(name, "").strip()]
    return {
        "configured": not missing,
        "provider": os.getenv("LLM_PROVIDER", ""),
        "model": os.getenv("LLM_MODEL", ""),
        "missing": missing,
    }


@app.get("/comparisons")
async def get_comparisons(user: dict[str, str] = Depends(require_user)):
    return {"results": list_comparison_rows(owner=user["username"])}


@app.post("/comparisons/export")
async def export_comparisons(
    body: ComparisonExportRequest,
    user: dict[str, str] = Depends(require_user),
):
    payload = export_comparison_csv(body.comparison_ids or None, owner=user["username"])
    filename = f"retrieval-comparison-{time.strftime('%Y%m%d-%H%M%S')}.csv"
    return Response(
        content=payload,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.delete("/comparisons")
async def remove_comparisons(
    body: ComparisonExportRequest,
    user: dict[str, str] = Depends(require_user),
):
    if not body.comparison_ids:
        raise HTTPException(status_code=422, detail="请指定要删除的对比记录")
    return {"deleted": delete_comparisons(body.comparison_ids, owner=user["username"])}


_frontend_dist = PROJECT_ROOT / "frontend" / "dist"
if _frontend_dist.is_dir():
    app.mount("/", StaticFiles(directory=str(_frontend_dist), html=True), name="frontend")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "backend.app:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        reload=True,
    )
