"""Pydantic 请求/响应模型"""

from pydantic import BaseModel, Field
from typing import Literal, Optional


# ── Auth ──

class AuthRequest(BaseModel):
    username: str
    password: str
    role: Optional[str] = "user"
    admin_code: Optional[str] = None


class AuthResponse(BaseModel):
    access_token: str
    username: str
    role: str


class UserInfo(BaseModel):
    username: str
    role: str


# ── Session ──

class SessionListItem(BaseModel):
    session_id: str
    title: str
    message_count: int
    updated_at: str


class SessionListResponse(BaseModel):
    sessions: list[SessionListItem]


class MessageItem(BaseModel):
    type: str  # "human" | "ai"
    content: str
    timestamp: str
    rag_trace: Optional[dict] = None


class SessionDetailResponse(BaseModel):
    messages: list[MessageItem]


# ── Chat ──

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4096)
    session_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,64}$')
    retrieval_backend: Literal["kg", "excel_hybrid"] = "kg"
    allow_web_fallback: bool = False
    comparison_id: Optional[str] = None
    candidate_id: Optional[str] = None
    choice_prompt_id: Optional[str] = None
    choice_key: Optional[str] = None
    refresh_choice_prompt_id: Optional[str] = None


class ComparisonExportRequest(BaseModel):
    comparison_ids: list[str] = Field(default_factory=list)
