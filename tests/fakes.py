"""A stand-in for `anthropic.AsyncAnthropic`: canned replies, no network."""

from types import SimpleNamespace
from typing import Optional


def make_message(
    text: str = "Hello from the assistant.",
    stop_reason: str = "end_turn",
    category: Optional[str] = None,
    thinking: Optional[str] = None,
):
    """A response shaped like `anthropic.types.Message` (only what the app reads)."""
    content = []
    if thinking is not None:
        content.append(SimpleNamespace(type="thinking", thinking=thinking))
    if text:
        content.append(SimpleNamespace(type="text", text=text))
    stop_details = SimpleNamespace(type="refusal", category=category, explanation=None) if stop_reason == "refusal" else None
    return SimpleNamespace(
        content=content,
        stop_reason=stop_reason,
        stop_details=stop_details,
        usage=SimpleNamespace(input_tokens=10, output_tokens=5),
    )


class ApiError(Exception):
    """Looks like an `anthropic.APIStatusError` to `should_fall_back`."""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class FakeStream:
    def __init__(self, client: "FakeClient"):
        self._client = client

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @property
    def text_stream(self):
        return self._chunks()

    async def _chunks(self):
        client = self._client
        for i, chunk in enumerate(client.chunks):
            if client.error and i >= client.tokens_before_failure:
                raise client.error
            yield chunk
        if client.error:
            raise client.error

    async def get_final_message(self):
        return self._client.message()


class FakeMessages:
    def __init__(self, client: "FakeClient"):
        self._client = client

    async def create(self, **params):
        self._client.calls.append(params)
        if self._client.error:
            raise self._client.error
        return self._client.message()

    def stream(self, **params):
        self._client.calls.append(params)
        return FakeStream(self._client)


class FakeClient:
    """
    Replies with `text` (streamed as `chunks`), or raises `error`, optionally
    after `tokens_before_failure` chunks. `calls` records every request.
    """

    def __init__(
        self,
        text: str = "Hello from the assistant.",
        chunks: Optional[list[str]] = None,
        error: Optional[BaseException] = None,
        tokens_before_failure: int = 0,
        stop_reason: str = "end_turn",
        category: Optional[str] = None,
        thinking: Optional[str] = None,
    ):
        self.text = text
        self.chunks = chunks if chunks is not None else ([text] if text else [])
        self.error = error
        self.tokens_before_failure = tokens_before_failure
        self.stop_reason = stop_reason
        self.category = category
        self.thinking = thinking
        self.calls: list[dict] = []
        self.messages = FakeMessages(self)

    def message(self):
        text = "".join(self.chunks) if self.chunks else self.text
        return make_message(text, self.stop_reason, self.category, self.thinking)
