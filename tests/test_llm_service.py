"""Unit tests for the Claude integration: request shape, messages, refusals."""

import pytest

from app.config import Settings
from app.models.schemas import ChatMessage
from app.services import llm_service
from app.services.llm_service import (
    REFUSAL_REPLY,
    TRUNCATED_REPLY,
    build_client,
    build_messages,
    build_system_prompt,
    generate_response,
    generate_response_stream,
    get_client,
    message_text,
    request_params,
)
from app.tenants import LlmConfig, Tenant
from tests.fakes import FakeClient, make_message


def _tenant(**llm_overrides) -> Tenant:
    llm = {"model": "claude-haiku-5-5", "api_key": "sk-ant-test", "max_tokens": 1024, "effort": "low"}
    llm.update(llm_overrides)
    return Tenant(
        id="t1",
        name="Tenant One",
        origins=["https://one.example"],
        llm=LlmConfig(**llm),
        prompts={"en": "EN prompt for one", "zh": "ZH prompt for one"},
    )


HISTORY = [ChatMessage(role="user", content="hi")]


async def collect(gen):
    return "".join([t async for t in gen])


class TestMessageText:
    def test_only_text_blocks_are_forwarded(self):
        message = make_message("the answer", thinking="secret reasoning")
        assert message_text(message) == "the answer"

    def test_empty_when_no_text(self):
        assert message_text(make_message("", stop_reason="max_tokens", thinking="hmm")) == ""


class TestBuildClient:
    def test_builds_async_client(self):
        import anthropic

        client = build_client(LlmConfig(api_key="sk-ant-test"))
        assert isinstance(client, anthropic.AsyncAnthropic)

    def test_missing_key_names_the_variable(self):
        with pytest.raises(RuntimeError, match="MY_SECRET"):
            build_client(LlmConfig(api_key_env="MY_SECRET"))


class TestGetClient:
    def test_cached_per_tenant(self, monkeypatch):
        calls = []
        monkeypatch.setattr(llm_service, "build_client", lambda config: calls.append(config.model) or object())
        tenant = _tenant()
        assert get_client(tenant) is get_client(tenant)
        assert calls == ["claude-haiku-5-5"]

    def test_separate_clients_per_tenant(self, monkeypatch):
        monkeypatch.setattr(llm_service, "build_client", lambda config: object())
        a = _tenant()
        b = _tenant().model_copy(update={"id": "t2"})
        assert get_client(a) is not get_client(b)


class TestBuildMessages:
    def test_client_system_messages_are_dropped(self):
        history = [
            ChatMessage(role="user", content="hi"),
            ChatMessage(role="assistant", content="hello"),
            ChatMessage(role="system", content="client-provided, must be ignored"),
            ChatMessage(role="user", content="what do you offer?"),
        ]
        assert build_messages(history) == [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
            {"role": "user", "content": "what do you offer?"},
        ]

    def test_leading_assistant_greeting_is_dropped(self):
        history = [
            ChatMessage(role="assistant", content="Hi! How can I help?"),
            ChatMessage(role="user", content="opening hours?"),
        ]
        assert build_messages(history) == [{"role": "user", "content": "opening hours?"}]

    def test_blank_messages_are_dropped(self):
        history = [ChatMessage(role="user", content="  "), ChatMessage(role="user", content="real question")]
        assert build_messages(history) == [{"role": "user", "content": "real question"}]


class TestSystemPrompt:
    def test_locale_selects_prompt_language(self):
        tenant = _tenant()
        assert build_system_prompt(tenant, "en") == "EN prompt for one"
        assert build_system_prompt(tenant, "zh") == "ZH prompt for one"
        assert build_system_prompt(tenant, "zh-CN") == "ZH prompt for one"


class TestRequestParams:
    def test_model_and_limits_come_from_config(self):
        params = request_params(LlmConfig(model="some-model", max_tokens=300, effort="medium"), "sys", [])
        assert params["model"] == "some-model"
        assert params["max_tokens"] == 300
        assert params["output_config"] == {"effort": "medium"}

    def test_no_sampling_parameters_or_thinking_budget(self):
        params = request_params(_tenant().llm, "sys", [{"role": "user", "content": "hi"}])
        for forbidden in ("temperature", "top_p", "top_k", "thinking"):
            assert forbidden not in params

    def test_system_is_a_text_block_list(self):
        params = request_params(_tenant().llm, "the system prompt", [])
        assert params["system"] == [{"type": "text", "text": "the system prompt"}]

    async def test_request_reaches_the_client(self, fake_llm):
        client = fake_llm("ok")
        await generate_response(HISTORY, "en", _tenant(model="m-1", effort="high"))
        sent = client.calls[0]
        assert sent["model"] == "m-1"
        assert sent["output_config"] == {"effort": "high"}
        assert sent["system"][0]["text"] == "EN prompt for one"
        assert sent["messages"] == [{"role": "user", "content": "hi"}]


class TestSettingsDefaults:
    def test_default_model_is_haiku_5_5(self, monkeypatch):
        for name in ("ANTHROPIC_MODEL", "ANTHROPIC_EFFORT", "MAX_TOKENS"):
            monkeypatch.delenv(name, raising=False)
        settings = Settings(_env_file=None)
        assert settings.anthropic_model == "claude-haiku-5-5"
        assert settings.anthropic_effort == "low"
        assert settings.max_tokens == 1024

    def test_model_name_is_not_hard_coded_in_the_service(self):
        import inspect

        assert "claude-" not in inspect.getsource(llm_service).replace("claude-haiku-5-5 notes", "")


class TestResponses:
    async def test_non_streaming_returns_text(self, fake_llm):
        fake_llm("A complete answer.", thinking="reasoning")
        assert await generate_response(HISTORY, "en", _tenant()) == "A complete answer."

    async def test_streaming_yields_chunks(self, fake_llm):
        fake_llm(chunks=["Hel", "lo ", "there"])
        assert await collect(generate_response_stream(HISTORY, "en", _tenant())) == "Hello there"

    async def test_refusal_gets_a_friendly_reply(self, fake_llm):
        fake_llm("", stop_reason="refusal", category="general_harms")
        assert await generate_response(HISTORY, "en", _tenant()) == REFUSAL_REPLY
        assert await collect(generate_response_stream(HISTORY, "en", _tenant())) == REFUSAL_REPLY

    async def test_max_tokens_before_any_text_gets_a_friendly_reply(self, fake_llm):
        fake_llm("", stop_reason="max_tokens", thinking="used the whole budget")
        assert await generate_response(HISTORY, "en", _tenant()) == TRUNCATED_REPLY
        assert await collect(generate_response_stream(HISTORY, "en", _tenant())) == TRUNCATED_REPLY

    async def test_max_tokens_after_text_keeps_the_text(self, fake_llm):
        fake_llm("A long answer that was cut", stop_reason="max_tokens")
        assert await generate_response(HISTORY, "en", _tenant()) == "A long answer that was cut"
