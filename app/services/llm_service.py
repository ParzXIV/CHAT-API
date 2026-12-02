"""
Claude integration through the official `anthropic` SDK.

Builds one async client per tenant model (cached), assembles the request and
streams replies. The model name, token limit and effort come from the
tenant's config (which defaults to the deployment settings); nothing here
names a model.

Claude Haiku 5.5 notes (checked against the Anthropic docs):
- It rejects non-default temperature/top_p/top_k, so none are sent.
- Adaptive thinking is on by default and thinking tokens count toward
  `max_tokens`, so `output_config.effort` is always sent (low for chat).
- It can decline a request: HTTP 200 with `stop_reason == "refusal"`. There
  is no server-side fallback for it, so the refusal is handled here.
"""

import logging
from typing import AsyncGenerator, Optional

import anthropic

from app.models.schemas import ChatMessage
from app.tenants import LlmConfig, Tenant

logger = logging.getLogger(__name__)

REFUSAL_REPLY = (
    "Sorry, I can't help with that one. Is there something else I can help you with, "
    "or would you like to speak with a person?"
)
TRUNCATED_REPLY = "Sorry, I couldn't finish that answer. Could you try asking again, or ask in a shorter way?"

_client_cache: dict[str, anthropic.AsyncAnthropic] = {}


def clear_llm_cache() -> None:
    _client_cache.clear()


def build_client(config: LlmConfig) -> anthropic.AsyncAnthropic:
    """
    Construct an Anthropic client from an LLM config.

    Raises:
        RuntimeError: If the API key is missing
    """
    if not config.api_key:
        raise RuntimeError(f"{config.api_key_env} environment variable is required")
    return anthropic.AsyncAnthropic(api_key=config.api_key)


def get_client(tenant: Tenant, candidate: int = 0) -> anthropic.AsyncAnthropic:
    """The tenant's client (primary or a fallback model), built on first use and cached."""
    key = f"{tenant.id}#{candidate}"
    client = _client_cache.get(key)
    if client is None:
        client = build_client(tenant.llm_candidates[candidate])
        _client_cache[key] = client
    return client


_FALLBACK_STATUSES = {408, 409, 425, 429, 500, 502, 503, 504, 529}
_FALLBACK_MARKERS = (
    "rate limit", "ratelimit", "quota", "credit", "overloaded", "unavailable",
    "not found", "internal server", "server error", "timeout", "timed out",
    "connection", "503", "502", "504", "529", "429",
)


def should_fall_back(error: BaseException) -> bool:
    """
    Would a different model plausibly succeed?

    True for overload, rate limits, exhausted credit, withdrawn models,
    upstream 5xx and connection failures. False for errors a second model
    would repeat: invalid requests and authentication problems.
    """
    status = getattr(error, "status_code", None)
    if isinstance(status, int):
        if status in _FALLBACK_STATUSES:
            return True
        if status in (400, 401, 403, 422):
            return False
    haystack = f"{type(error).__name__} {error}".lower()
    if any(word in haystack for word in ("invalid_request", "authentication", "permission", "invalid x-api-key")):
        return False
    return any(marker in haystack for marker in _FALLBACK_MARKERS)


def build_system_prompt(tenant: Tenant, locale: str) -> str:
    """The tenant's prompt for the locale."""
    return tenant.prompt(locale)


def build_messages(messages: list[ChatMessage]) -> list[dict]:
    """
    Convert API messages to Anthropic messages.

    Client-supplied system messages are dropped: the prompt is ours. The API
    needs the first message to be from the user and rejects empty content, so
    leading assistant turns (such as the widget greeting) and blanks are dropped.
    """
    converted: list[dict] = []
    for msg in messages:
        if msg.role not in ("user", "assistant") or not msg.content.strip():
            continue
        if not converted and msg.role == "assistant":
            continue
        converted.append({"role": msg.role, "content": msg.content})
    return converted


def request_params(config: LlmConfig, system: str, messages: list[dict]) -> dict:
    """The Messages API request. No sampling parameters (Claude Haiku 5.5 rejects them)."""
    return {
        "model": config.model,
        "max_tokens": config.max_tokens,
        # A list of blocks, so a cache_control breakpoint can be added to it later.
        "system": [{"type": "text", "text": system}],
        "messages": messages,
        "output_config": {"effort": config.effort},
    }


def message_text(message: anthropic.types.Message) -> str:
    """Plain text of a response; thinking and other blocks are not forwarded."""
    return "".join(block.text for block in message.content if block.type == "text")


def _log_usage(tenant: Tenant, config: LlmConfig, message: anthropic.types.Message) -> None:
    usage = message.usage
    logger.info(
        f"tenant={tenant.id} model={config.model} stop={message.stop_reason} "
        f"input_tokens={usage.input_tokens} output_tokens={usage.output_tokens}"
    )


def _fallback_text(message: anthropic.types.Message, produced: bool) -> Optional[str]:
    """What to tell the visitor when the model refused or ran out of tokens without answering."""
    if message.stop_reason == "refusal":
        category = getattr(getattr(message, "stop_details", None), "category", None)
        logger.warning(f"Model declined the request (category={category})")
        return None if produced else REFUSAL_REPLY
    if message.stop_reason == "max_tokens" and not produced:
        logger.warning("Reply hit max_tokens before any text (thinking can use the whole budget)")
        return TRUNCATED_REPLY
    return None


def _log_fallback(tenant: Tenant, failed: LlmConfig, next_config: LlmConfig, error: BaseException) -> None:
    logger.warning(
        f"tenant={tenant.id} fell back from {failed.model} to {next_config.model}: "
        f"{type(error).__name__}: {str(error)[:200]}"
    )


async def generate_response(messages: list[ChatMessage], locale: str, tenant: Tenant) -> str:
    """Complete (non-streaming) reply, trying fallback models on retryable failures."""
    system = build_system_prompt(tenant, locale)
    converted = build_messages(messages)
    logger.info(f"Generating response: tenant={tenant.id}, messages={len(converted)}")
    candidates = tenant.llm_candidates
    for index, config in enumerate(candidates):
        try:
            response = await get_client(tenant, index).messages.create(
                **request_params(config, system, converted)
            )
        except Exception as error:
            if index == len(candidates) - 1 or not should_fall_back(error):
                raise
            _log_fallback(tenant, config, candidates[index + 1], error)
            continue
        _log_usage(tenant, config, response)
        text = message_text(response)
        return text or _fallback_text(response, produced=False) or ""
    raise RuntimeError("no model candidates configured")


async def generate_response_stream(
    messages: list[ChatMessage], locale: str, tenant: Tenant
) -> AsyncGenerator[str, None]:
    """
    Streaming reply, yielding text as it arrives.

    Falls back to the next configured model when the current one fails before
    producing any text. Once text has been streamed the request stays on that
    model, so a reply is never spliced from two models.
    """
    system = build_system_prompt(tenant, locale)
    converted = build_messages(messages)
    logger.info(f"Streaming response: tenant={tenant.id}, messages={len(converted)}")
    candidates = tenant.llm_candidates
    for index, config in enumerate(candidates):
        produced = False
        try:
            async with get_client(tenant, index).messages.stream(
                **request_params(config, system, converted)
            ) as stream:
                async for text in stream.text_stream:
                    if text:
                        produced = True
                        yield text
                final = await stream.get_final_message()
            _log_usage(tenant, config, final)
            notice = _fallback_text(final, produced)
            if notice:
                yield notice
            return
        except Exception as error:
            if produced or index == len(candidates) - 1 or not should_fall_back(error):
                raise
            _log_fallback(tenant, config, candidates[index + 1], error)
