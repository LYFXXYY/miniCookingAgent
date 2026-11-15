"""Server-side relay for Qwen3-ASR realtime transcription.

The browser sends raw PCM16 chunks to this module. Audio is kept in memory only
long enough to forward each chunk to Model Studio; it is never logged or stored.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import WebSocket, WebSocketDisconnect
from websockets import connect
from websockets.exceptions import ConnectionClosed

from backend.asr_corpus import build_corpus_from_records
from backend.excel_rag.index_store import resolve_index_dir
from backend.excel_rag.source import load_excel_recipe_records


PROJECT_ROOT = Path(__file__).resolve().parent.parent
_CLIENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,128}$")


@dataclass(frozen=True)
class AsrSettings:
    region: str
    workspace_id: str
    model: str
    language: str
    api_key: str
    max_connections: int
    max_duration_seconds: int
    corpus_max_chars: int

    @classmethod
    def from_env(cls) -> "AsrSettings":
        return cls(
            region=os.getenv("ASR_REGION", "beijing").strip().lower(),
            workspace_id=os.getenv("ASR_WORKSPACE_ID", "").strip(),
            model=os.getenv("ASR_MODEL", "qwen3-asr-flash-realtime").strip(),
            language=os.getenv("ASR_LANGUAGE", "zh").strip(),
            api_key=(os.getenv("ASR_API_KEY", "").strip() or os.getenv("LLM_API_KEY", "").strip()),
            max_connections=_env_int("ASR_MAX_CONNECTIONS", 20, minimum=1),
            max_duration_seconds=_env_int("ASR_MAX_DURATION_SECONDS", 60, minimum=1),
            corpus_max_chars=_env_int("ASR_CORPUS_MAX_CHARS", 6000, minimum=0),
        )

    @property
    def websocket_url(self) -> str:
        region_host = {"beijing": "cn-beijing.maas.aliyuncs.com"}[self.region]
        return (
            f"wss://{self.workspace_id}.{region_host}"
            f"/api-ws/v1/realtime?model={self.model}"
        )

    def missing(self) -> list[str]:
        missing: list[str] = []
        if self.region != "beijing":
            missing.append("ASR_REGION=beijing")
        if not self.workspace_id:
            missing.append("ASR_WORKSPACE_ID")
        if not self.api_key:
            missing.append("ASR_API_KEY/LLM_API_KEY")
        return missing


class AsrConnectionLimiter:
    """Bound concurrent sessions and reject duplicate browser client IDs."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._clients: set[str] = set()

    async def acquire(self, client_id: str, limit: int) -> bool:
        async with self._lock:
            if client_id in self._clients or len(self._clients) >= limit:
                return False
            self._clients.add(client_id)
            return True

    async def release(self, client_id: str) -> None:
        async with self._lock:
            self._clients.discard(client_id)


_limiter = AsrConnectionLimiter()


def _env_int(name: str, default: int, *, minimum: int) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


def _origin_allowed(websocket: WebSocket) -> bool:
    origin = websocket.headers.get("origin", "").strip()
    if not origin:
        return False
    configured = {
        item.strip().rstrip("/")
        for item in os.getenv("ASR_ALLOWED_ORIGINS", "").split(",")
        if item.strip()
    }
    if configured:
        return origin.rstrip("/") in configured
    parsed_origin = urlparse(origin)
    request_host = websocket.headers.get("host", "").lower()
    return bool(
        parsed_origin.scheme in {"http", "https"}
        and parsed_origin.netloc.lower() == request_host
    )


def _resolve_excel_source() -> Path:
    configured = os.getenv("MINICOOK_EXCEL_RAG_SOURCE", "").strip()
    if not configured:
        return PROJECT_ROOT / "config" / "拆分火力过程-来自寻医问道-可以上知识图谱-26-07-10.xlsx"
    path = Path(configured)
    return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


@lru_cache(maxsize=4)
def _cached_corpus(source: str, modified_ns: int, max_chars: int) -> str:
    del modified_ns
    records = load_excel_recipe_records(Path(source))
    return build_corpus_from_records(records, max_chars=max_chars)


@lru_cache(maxsize=4)
def _cached_corpus_artifact(path: str, modified_ns: int, max_chars: int) -> str:
    del modified_ns
    return Path(path).read_text(encoding="utf-8")[:max_chars]


def build_asr_corpus(max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    artifact = resolve_index_dir() / "asr_corpus.txt"
    if artifact.is_file():
        return _cached_corpus_artifact(str(artifact), artifact.stat().st_mtime_ns, max_chars)
    source = _resolve_excel_source()
    if not source.is_file():
        return ""
    return _cached_corpus(str(source), source.stat().st_mtime_ns, max_chars)


def _event(event_type: str, **payload: Any) -> str:
    return json.dumps(
        {"event_id": f"event_{uuid.uuid4().hex}", "type": event_type, **payload},
        ensure_ascii=False,
    )


async def _send_browser(websocket: WebSocket, payload: dict[str, Any]) -> None:
    try:
        await websocket.send_json(payload)
    except (RuntimeError, WebSocketDisconnect):
        pass


async def _receive_upstream(upstream: Any, browser: WebSocket) -> str:
    try:
        async for raw in upstream:
            try:
                event = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                continue
            event_type = str(event.get("type") or "")
            if event_type == "conversation.item.input_audio_transcription.text":
                await _send_browser(
                    browser,
                    {"type": "transcript.partial", "text": f"{event.get('text') or ''}{event.get('stash') or ''}"},
                )
            elif event_type == "conversation.item.input_audio_transcription.completed":
                await _send_browser(
                    browser,
                    {"type": "transcript.final", "text": str(event.get("transcript") or "")},
                )
            elif event_type == "session.finished":
                await _send_browser(browser, {"type": "session.completed"})
                return "finished"
            elif event_type in {"error", "conversation.item.input_audio_transcription.failed"}:
                await _send_browser(
                    browser,
                    {"type": "error", "code": "recognition_failed", "message": "语音识别失败，请重试"},
                )
                return "error"
    except ConnectionClosed:
        return "closed"
    return "closed"


async def _receive_browser(browser: WebSocket, upstream: Any) -> str:
    while True:
        message = await browser.receive()
        message_type = message.get("type")
        if message_type == "websocket.disconnect":
            return "disconnect"
        audio = message.get("bytes")
        if audio:
            await upstream.send(
                _event("input_audio_buffer.append", audio=base64.b64encode(audio).decode("ascii"))
            )
            continue
        raw_text = message.get("text")
        if not raw_text:
            continue
        try:
            command = json.loads(raw_text)
        except json.JSONDecodeError:
            continue
        if command.get("type") == "stop":
            await upstream.send(_event("input_audio_buffer.commit"))
            await upstream.send(_event("session.finish"))
            return "stop"
        if command.get("type") == "cancel":
            return "cancel"


async def _wait_until_configured(
    upstream: Any,
    browser: WebSocket,
    *,
    max_duration_seconds: int,
) -> bool:
    while True:
        raw = await asyncio.wait_for(upstream.recv(), timeout=15)
        event = json.loads(raw)
        event_type = event.get("type")
        if event_type == "session.created":
            continue
        if event_type == "session.updated":
            await _send_browser(
                browser,
                {"type": "session.ready", "max_duration_seconds": max_duration_seconds},
            )
            return True
        if event_type == "error":
            await _send_browser(
                browser,
                {"type": "error", "code": "upstream_rejected", "message": "语音服务连接失败，请检查服务器配置"},
            )
            return False


async def handle_asr_websocket(websocket: WebSocket, client_id: str) -> None:
    """Relay one browser recording session to Qwen3-ASR."""
    await websocket.accept()
    settings = AsrSettings.from_env()
    if not _origin_allowed(websocket):
        await _send_browser(
            websocket,
            {"type": "error", "code": "origin_rejected", "message": "当前页面不允许使用语音服务"},
        )
        await websocket.close(code=1008)
        return
    if settings.missing():
        await _send_browser(
            websocket,
            {"type": "error", "code": "asr_not_configured", "message": "语音服务尚未配置"},
        )
        await websocket.close(code=1011)
        return
    if not _CLIENT_ID_PATTERN.fullmatch(client_id):
        await _send_browser(
            websocket,
            {"type": "error", "code": "invalid_client", "message": "语音会话标识无效，请刷新页面"},
        )
        await websocket.close(code=1008)
        return
    if not await _limiter.acquire(client_id, settings.max_connections):
        await _send_browser(
            websocket,
            {"type": "error", "code": "asr_busy", "message": "当前语音服务繁忙，请稍后重试"},
        )
        await websocket.close(code=1013)
        return

    try:
        headers = {
            "Authorization": f"Bearer {settings.api_key}",
            "OpenAI-Beta": "realtime=v1",
        }
        async with connect(
            settings.websocket_url,
            extra_headers=headers,
            open_timeout=15,
            close_timeout=5,
            max_size=2 * 1024 * 1024,
        ) as upstream:
            transcription: dict[str, Any] = {"language": settings.language}
            corpus = await asyncio.to_thread(build_asr_corpus, settings.corpus_max_chars)
            if corpus:
                transcription["corpus"] = {"text": corpus}
            await upstream.send(
                _event(
                    "session.update",
                    session={
                        "modalities": ["text"],
                        "input_audio_format": "pcm",
                        "sample_rate": 16000,
                        "input_audio_transcription": transcription,
                        "turn_detection": None,
                    },
                )
            )
            if not await _wait_until_configured(
                upstream,
                websocket,
                max_duration_seconds=settings.max_duration_seconds,
            ):
                return

            upstream_task = asyncio.create_task(_receive_upstream(upstream, websocket))
            browser_task = asyncio.create_task(_receive_browser(websocket, upstream))
            try:
                done, _ = await asyncio.wait(
                    {browser_task, upstream_task},
                    timeout=settings.max_duration_seconds + 5,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not done:
                    await _send_browser(websocket, {"type": "session.limit", "seconds": settings.max_duration_seconds})
                    await upstream.send(_event("input_audio_buffer.commit"))
                    await upstream.send(_event("session.finish"))
                    await asyncio.wait_for(upstream_task, timeout=20)
                elif browser_task in done and browser_task.result() == "stop":
                    await asyncio.wait_for(upstream_task, timeout=20)
            finally:
                for task in (browser_task, upstream_task):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(browser_task, upstream_task, return_exceptions=True)
    except (asyncio.TimeoutError, ConnectionClosed, OSError):
        await _send_browser(
            websocket,
            {"type": "error", "code": "asr_unavailable", "message": "语音识别连接中断，请重试"},
        )
    except WebSocketDisconnect:
        pass
    except Exception:
        # Do not expose upstream payloads, credentials, or server traces to the browser.
        await _send_browser(
            websocket,
            {"type": "error", "code": "asr_internal_error", "message": "语音识别暂时不可用，请稍后重试"},
        )
    finally:
        await _limiter.release(client_id)
        try:
            await websocket.close()
        except (RuntimeError, WebSocketDisconnect):
            pass
