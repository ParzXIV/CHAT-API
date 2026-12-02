"""
Pydantic models for API request/response schemas.
"""

from pydantic import BaseModel, Field, field_validator
from typing import Literal, Optional

from app.languages import SUPPORTED_LOCALES


# Hard ceilings on what a client may send. They bound cost and log abuse; the
# per-tenant limits in routes/chat.py are tighter for visitor messages.
MAX_MESSAGE_CHARS = 8000
MAX_HISTORY_MESSAGES = 100


class ChatMessage(BaseModel):
    """Individual chat message in conversation history."""

    role: Literal["user", "assistant", "system"]
    content: str = Field(..., max_length=MAX_MESSAGE_CHARS)


class ChatRequest(BaseModel):
    """Request body for chat endpoints."""

    site: Optional[str] = Field(
        None, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$",
        description="Tenant id; normally inferred from the Origin header",
    )
    # Logged, so restricted to characters that cannot forge a log line.
    session_id: str = Field(
        ..., min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$",
        description="Unique session identifier from client",
    )
    messages: list[ChatMessage] = Field(..., max_length=MAX_HISTORY_MESSAGES, description="Conversation history")
    page_url: str = Field("", max_length=2000, description="Current page URL for context")
    locale: str = Field("en", max_length=10, description="Response language preference (see app/languages.py)")

    @field_validator("locale")
    @classmethod
    def _supported_locale(cls, value: str) -> str:
        if value not in SUPPORTED_LOCALES:
            raise ValueError(f"locale must be one of {', '.join(SUPPORTED_LOCALES)}")
        return value


class ChatResponse(BaseModel):
    """Response body for non-streaming chat endpoint."""

    reply: str = Field(..., description="Assistant's response")
    session_id: str = Field(..., description="Session identifier echoed back")


class HealthResponse(BaseModel):
    """Response body for health check endpoint."""

    status: str = "healthy"
    version: str = "1.0.0"
    model: str = Field(..., description="Claude model of the default tenant")
    tenants: list[str] = Field(default_factory=list, description="Configured tenant ids")
