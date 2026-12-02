"""
Chat endpoints with SSE streaming support.

Every request is resolved to a tenant, rate limited, validated, trimmed to the
recent history, and answered by the tenant's Claude model.
"""

import asyncio
import logging
import traceback
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sse_starlette.sse import EventSourceResponse

from app.config import Settings, get_settings
from app.middleware.rate_limit import check_rate_limit
from app.models.schemas import ChatMessage, ChatRequest, ChatResponse
from app.services.llm_service import generate_response, generate_response_stream
from app.tenants import Tenant, TenantRegistry, get_registry

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])


def validate_request(body: ChatRequest, tenant: Tenant, settings: Optional[Settings] = None) -> None:
    """
    Enforce the cost-protection limits.

    Raises:
        HTTPException: 400 Bad Request if validation fails
    """
    settings = settings or get_settings()

    if len(body.messages) > settings.max_messages_per_session:
        raise HTTPException(
            status_code=400,
            detail=f"Conversation too long. Maximum {settings.max_messages_per_session} messages allowed.",
        )

    user_messages = [m for m in body.messages if m.role == "user"]
    if not user_messages:
        raise HTTPException(status_code=400, detail="At least one user message is required.")
    if user_messages:
        limit = tenant.max_input_length(settings)
        if len(user_messages[-1].content) > limit:
            raise HTTPException(
                status_code=400,
                detail=f"Message too long. Maximum {limit} characters allowed.",
            )


def truncate_messages(messages: list, max_context: Optional[int] = None) -> list:
    """Keep only the most recent messages to bound token usage."""
    if max_context is None:
        max_context = get_settings().max_context_messages
    if len(messages) <= max_context:
        return messages
    return messages[-max_context:]


def _prepare(request: Request, body: ChatRequest, registry: TenantRegistry) -> tuple[Tenant, list[ChatMessage]]:
    """Shared front half of every chat endpoint."""
    tenant = registry.resolve(request, body.site)
    check_rate_limit(request, tenant)
    validate_request(body, tenant)
    truncated = truncate_messages(body.messages)
    logger.info(
        f"Chat request: tenant={tenant.id}, session={body.session_id}, locale={body.locale}, "
        f"messages={len(body.messages)}, truncated={len(truncated)}"
    )
    return tenant, truncated


def _sse_response(request: Request, tenant: Tenant, body: ChatRequest, messages: list[ChatMessage]) -> EventSourceResponse:
    """Stream tokens as SSE, stopping early if the client goes away."""

    async def event_generator():
        try:
            async for token in generate_response_stream(messages, body.locale, tenant):
                if await request.is_disconnected():
                    logger.info(f"Client disconnected: session={body.session_id}")
                    break
                yield {"event": "token", "data": token}

            if not await request.is_disconnected():
                yield {"event": "done", "data": ""}
                logger.info(f"Stream complete: session={body.session_id}")

        except asyncio.CancelledError:
            logger.info(f"Stream cancelled: session={body.session_id}")

        except Exception as e:
            logger.error(f"Stream error: session={body.session_id}\n{traceback.format_exc()}")
            yield {"event": "error", "data": str(e)}

    return EventSourceResponse(event_generator())


@router.post("/stream")
async def chat_stream(request: Request, body: ChatRequest, registry: TenantRegistry = Depends(get_registry)):
    """
    SSE streaming chat endpoint.

    Events: `token` (text chunk), `done` (completion), `error` (message).
    The stream stops if the client disconnects, so abandoned tabs do not
    keep consuming model output.
    """
    tenant, messages = _prepare(request, body, registry)
    return _sse_response(request, tenant, body, messages)


@router.post("", response_model=ChatResponse)
async def chat(request: Request, body: ChatRequest, registry: TenantRegistry = Depends(get_registry)) -> ChatResponse:
    """Non-streaming chat endpoint: the complete reply in one JSON body."""
    tenant, messages = _prepare(request, body, registry)

    try:
        reply = await generate_response(messages, body.locale, tenant)
        logger.info(f"Chat complete: session={body.session_id}, reply_length={len(reply)}")
        return ChatResponse(reply=reply, session_id=body.session_id)

    except Exception as e:
        logger.error(f"Chat error: session={body.session_id}\n{traceback.format_exc()}")
        raise HTTPException(status_code=500, detail=str(e))
