from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


class UserPublic(BaseModel):
    id: int
    username: str
    role: Literal["student", "admin"]
    created_at: str | None = None


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserPublic


class SessionCreateRequest(BaseModel):
    title: str = Field(default="新会话", min_length=1, max_length=80)

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("会话标题不能为空。")
        return value


class SessionPublic(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str
    last_message: str | None = None


class SendMessageRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)

    @field_validator("question")
    @classmethod
    def clean_question(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("问题不能为空。")
        return value


class MessagePublic(BaseModel):
    id: int
    session_id: str
    role: str
    content: str
    citations: list[dict] = Field(default_factory=list)
    created_at: str
    trace_id: str | None = None
    citation_status: str | None = None


class ChatResponse(BaseModel):
    session_id: str
    message_id: int | None = None
    trace_id: str | None = None
    answer: str
    status: str
    citation_status: str | None = None
    citations: list[dict] = Field(default_factory=list)
    tool_trace: list[dict] = Field(default_factory=list)
    usage: dict = Field(default_factory=dict)
    history_turns: int
    elapsed_ms: int
    trace_saved: bool
    warning: str | None = None


class TraceSummary(BaseModel):
    id: str
    session_id: str
    user_id: int
    username: str
    user_query: str
    final_answer: str | None
    tool_call_count: int
    elapsed_ms: int
    status: str
    citation_status: str | None
    created_at: str
