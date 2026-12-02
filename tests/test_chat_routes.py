"""HTTP-level tests for the chat endpoints, using a canned LLM."""

import pytest

from app.config import get_settings
from app.routes import chat as chat_routes
from app.services import llm_service
from tests.conftest import chat_payload


async def read_sse(response):
    """Collect (event, data) pairs from an SSE response body."""
    events = []
    current = "message"
    async for line in response.aiter_lines():
        line = line.rstrip("\r")
        if line.startswith(":"):
            continue  # keep-alive ping
        if line.startswith("event:"):
            current = line[6:].strip()
        elif line.startswith("data:"):
            # SSE allows exactly one optional space after the colon; anything
            # beyond that is payload (a single-space token must survive).
            data = line[5:]
            if data.startswith(" "):
                data = data[1:]
            events.append((current, data))
    return events


class TestHealth:
    def test_health_reports_model_and_tenants(self, client):
        r = client.get("/health")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "healthy"
        assert body["model"] == get_settings().anthropic_model
        assert body["tenants"] == ["default"]

    def test_root_lists_docs(self, client):
        assert client.get("/").json()["docs"] == "/docs"


class TestStreaming:
    async def test_tokens_then_done(self, async_client, fake_llm):
        fake_llm("Hi there!")
        async with async_client.stream("POST", "/chat/stream", json=chat_payload("hello")) as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            events = await read_sse(r)

        tokens = [d for e, d in events if e == "token"]
        assert "".join(tokens) == "Hi there!"
        assert events[-1][0] == "done"
        assert not any(e == "error" for e, _ in events)

    async def test_llm_failure_becomes_error_event(self, async_client, monkeypatch):
        from app.services import llm_service

        def boom(tenant=None, candidate=0):
            raise RuntimeError("provider exploded")

        monkeypatch.setattr(llm_service, "get_client", boom)

        async with async_client.stream("POST", "/chat/stream", json=chat_payload("hello")) as r:
            events = await read_sse(r)

        # The visitor gets a generic message; the internal detail must not leak.
        assert events == [("error", chat_routes.GENERIC_ERROR)]
        assert "provider exploded" not in str(events)

    async def test_refusal_reaches_the_visitor_as_text(self, async_client, fake_llm):
        fake_llm("", stop_reason="refusal")
        async with async_client.stream("POST", "/chat/stream", json=chat_payload("hello")) as r:
            events = await read_sse(r)
        assert "".join(d for e, d in events if e == "token") == llm_service.REFUSAL_REPLY
        assert events[-1][0] == "done"

    async def test_widget_greeting_as_first_message_is_accepted(self, async_client, fake_llm):
        client = fake_llm("ok")
        payload = chat_payload("Hi! How can I help?", "opening hours?")
        payload["messages"][0]["role"] = "assistant"
        payload["messages"][1]["role"] = "user"
        async with async_client.stream("POST", "/chat/stream", json=payload) as r:
            await read_sse(r)
        assert client.calls[0]["messages"] == [{"role": "user", "content": "opening hours?"}]


class TestNonStreaming:
    def test_reply_and_session_echo(self, client, fake_llm):
        fake_llm("A complete answer.")
        r = client.post("/chat", json=chat_payload("hello"))
        assert r.status_code == 200
        assert r.json() == {"reply": "A complete answer.", "session_id": "test-session"}


class TestNoVectorStore:
    """The RAG/Pinecone path is gone: the app answers from the system prompt alone."""

    @pytest.mark.parametrize("method,path", [
        ("get", "/rag/status"),
        ("get", "/rag/documents"),
        ("post", "/chat/rag"),
        ("post", "/chat/rag/stream"),
        ("get", "/admin"),
    ])
    def test_rag_routes_do_not_exist(self, client, method, path):
        assert getattr(client, method)(path).status_code in (404, 405)

    def test_chat_works_without_any_vector_store_settings(self, client, fake_llm, monkeypatch):
        for name in ("PINECONE_API_KEY", "GCS_BUCKET"):
            monkeypatch.delenv(name, raising=False)
        fake_llm("fine")
        assert client.post("/chat", json=chat_payload("hello")).json()["reply"] == "fine"

    def test_app_imports_no_vector_store_or_langchain_modules(self):
        import subprocess
        import sys

        code = (
            "import sys, app.main; "
            "bad = sorted(m for m in sys.modules if m.split('.')[0] in "
            "('pinecone', 'langchain', 'langchain_core', 'langchain_openai', 'langchain_anthropic', "
            "'langchain_google_genai', 'google.cloud', 'tiktoken', 'pypdf')); "
            "print(bad); sys.exit(1 if bad else 0)"
        )
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**__import__("os").environ, "TENANTS_FILE": ""})
        assert done.returncode == 0, done.stdout + done.stderr


class TestInputBounds:
    """Everything a client sends is bounded, so no field can inflate cost or forge logs."""

    def test_an_old_oversized_visitor_message_is_rejected_too(self, client, fake_llm):
        fake_llm()
        r = client.post("/chat", json=chat_payload("x" * 501, "ok", "short question"))
        assert r.status_code == 400
        assert "too long" in r.json()["detail"].lower()

    def test_oversized_assistant_turn_rejected(self, client, fake_llm):
        fake_llm()
        r = client.post("/chat", json=chat_payload("hi", "a" * 8001, "and then?"))
        assert r.status_code == 422

    @pytest.mark.parametrize("session_id", ["line\nbreak", "x" * 101, "", "with space", "<script>"])
    def test_bad_session_id_rejected(self, client, session_id):
        payload = chat_payload("hi")
        payload["session_id"] = session_id
        assert client.post("/chat", json=payload).status_code == 422

    def test_widget_style_session_id_accepted(self, client, fake_llm):
        fake_llm()
        payload = chat_payload("hi")
        payload["session_id"] = "1764700000000-k3j9x2a"
        assert client.post("/chat", json=payload).status_code == 200

    @pytest.mark.parametrize("site", ["a b", "../x", "x" * 65, "t;rm"])
    def test_bad_site_rejected(self, client, site):
        assert client.post("/chat", json=chat_payload("hi", site=site)).status_code == 422

    def test_page_url_is_bounded(self, client):
        payload = chat_payload("hi")
        payload["page_url"] = "https://example.com/?" + "q" * 2000
        assert client.post("/chat", json=payload).status_code == 422

    def test_history_length_is_bounded_before_processing(self, client):
        assert client.post("/chat", json=chat_payload(*["m"] * 101)).status_code == 422


class TestErrorsDoNotLeak:
    def test_non_streaming_failure_is_generic(self, client, monkeypatch):
        def boom(tenant=None, candidate=0):
            raise RuntimeError("secret upstream detail req_123")

        monkeypatch.setattr(llm_service, "get_client", boom)
        r = client.post("/chat", json=chat_payload("hello"))
        assert r.status_code == 500
        assert r.json()["detail"] == chat_routes.GENERIC_ERROR
        assert "secret upstream detail" not in r.text


class TestValidation:
    def test_message_too_long(self, client, fake_llm):
        fake_llm()
        r = client.post("/chat", json=chat_payload("x" * 501))
        assert r.status_code == 400
        assert "too long" in r.json()["detail"].lower()

    def test_too_many_messages(self, client, fake_llm):
        fake_llm()
        r = client.post("/chat", json=chat_payload(*["m"] * 21))
        assert r.status_code == 400
        assert "conversation too long" in r.json()["detail"].lower()

    def test_conversation_without_a_user_message_rejected(self, client, fake_llm):
        fake_llm()
        payload = chat_payload("x")
        payload["messages"][0]["role"] = "assistant"
        r = client.post("/chat", json=payload)
        assert r.status_code == 400
        assert "user message" in r.json()["detail"].lower()

    def test_invalid_locale_rejected(self, client):
        r = client.post("/chat", json=chat_payload("hi", locale="fr"))
        assert r.status_code == 422

    def test_invalid_role_rejected(self, client):
        payload = chat_payload("hi")
        payload["messages"][0]["role"] = "robot"
        assert client.post("/chat", json=payload).status_code == 422


class TestTruncation:
    def test_keeps_last_n_messages(self):
        assert chat_routes.truncate_messages(list(range(10)), max_context=3) == [7, 8, 9]

    def test_short_history_untouched(self):
        assert chat_routes.truncate_messages([1, 2], max_context=3) == [1, 2]

    def test_default_comes_from_settings(self, monkeypatch):
        monkeypatch.setattr(get_settings(), "max_context_messages", 2)
        assert chat_routes.truncate_messages([1, 2, 3]) == [2, 3]


class TestCors:
    def test_allowed_origin_gets_header(self, client):
        r = client.options(
            "/chat/stream",
            headers={
                "Origin": "https://example.com",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert r.headers.get("access-control-allow-origin") == "https://example.com"

    def test_credentials_are_not_allowed(self, client):
        r = client.options(
            "/chat/stream",
            headers={"Origin": "https://example.com", "Access-Control-Request-Method": "POST"},
        )
        assert "access-control-allow-credentials" not in r.headers

    def test_unknown_origin_gets_no_header(self, client):
        r = client.options(
            "/chat/stream",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert "access-control-allow-origin" not in r.headers
