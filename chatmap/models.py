"""Pydantic models for Chatmap data structures."""

from datetime import UTC, datetime
from typing import Optional

from pydantic import BaseModel, Field


class SessionRecord(BaseModel):
    """A capture session (one proxy run)."""

    id: Optional[int] = None
    name: Optional[str] = None
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    ended_at: Optional[datetime] = None
    metadata: dict = Field(default_factory=dict)


class ConversationRecord(BaseModel):
    """A conversation: a sequence of request/response pairs to the same endpoint."""

    id: Optional[int] = None
    session_id: int
    endpoint: str
    model: Optional[str] = None
    provider: str = "unknown"
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    message_count: int = 0
    summary: Optional[str] = None


class MessageRecord(BaseModel):
    """A single captured HTTP message (request or response)."""

    id: Optional[int] = None
    conversation_id: int
    direction: str  # 'request' or 'response'
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    method: Optional[str] = None
    url: Optional[str] = None
    status_code: Optional[int] = None
    headers: dict = Field(default_factory=dict)
    body_raw: Optional[str] = None
    body_parsed: dict = Field(default_factory=dict)
    role: Optional[str] = None
    content: Optional[str] = None
    model: Optional[str] = None
    tokens_in: Optional[int] = None
    tokens_out: Optional[int] = None
    duration_ms: Optional[int] = None


class TagRecord(BaseModel):
    """An auto-detected tag on a message."""

    id: Optional[int] = None
    message_id: int
    tag_type: str
    tag_value: str
    pattern: Optional[str] = None
    context: Optional[str] = None
    confidence: float = 1.0
