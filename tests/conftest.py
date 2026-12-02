"""
Shared test fixtures.

The application reads its configuration once at import time, so the
environment is pinned here before anything from `app` is imported. No
test talks to the real Anthropic API or any other service.
"""

import os
import textwrap

# Deterministic configuration for every test module. Must run before `app`
# is imported anywhere in the test session.
os.environ.update(
    {
        "TENANTS_FILE": "",
        "ANTHROPIC_API_KEY": "test-key",
        "CORS_ORIGINS": "https://example.com,http://localhost:5173",
        "RATE_LIMIT_REQUESTS": "1000",
        "RATE_LIMIT_WINDOW": "60",
        "MAX_INPUT_LENGTH": "500",
        "MAX_MESSAGES_PER_SESSION": "20",
        "MAX_CONTEXT_MESSAGES": "10",
        "APP_ENV": "test",
        "LOG_LEVEL": "WARNING",
    }
)

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from app.main import app, create_app
from app.services import llm_service
from app.tenants import load_tenants_file
from tests.fakes import FakeClient


@pytest.fixture(autouse=True)
def reset_sse_state():
    """sse-starlette keeps loop-bound shutdown state; reset it per test."""
    try:
        from sse_starlette.sse import AppStatus

        if hasattr(AppStatus, "should_exit_event"):
            AppStatus.should_exit_event = None
    except ImportError:  # pragma: no cover
        pass
    yield


@pytest.fixture(autouse=True)
def clear_llm_cache():
    llm_service.clear_llm_cache()
    yield
    llm_service.clear_llm_cache()


@pytest.fixture
def fake_llm(monkeypatch):
    """
    Replace the Anthropic client factory with a canned client.

    Returns a function so tests can choose the reply text (and other
    FakeClient options); the function returns the client for inspection.
    """

    def _install(reply: str = "Hello from the assistant.", **options):
        client = FakeClient(reply, **options)
        monkeypatch.setattr(llm_service, "get_client", lambda tenant=None, candidate=0: client)
        return client

    return _install


@pytest.fixture
def client():
    """Synchronous test client for plain JSON endpoints."""
    return TestClient(app)


@pytest.fixture
async def async_client():
    """Async client for streaming (SSE) endpoints."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


TWO_TENANTS_YAML = textwrap.dedent(
    """
    default: studio
    tenants:
      studio:
        name: Art Studio
        origins:
          - https://studio.example
          - http://localhost:5173
        llm:
          model: claude-haiku-5-5
          api_key_env: STUDIO_KEY
        prompts:
          en: You are the Studio assistant.
          zh: 您是工作室助手。
        limits:
          rate_limit_requests: 2
          max_input_length: 40
      consultancy:
        name: Consultancy
        origins:
          - https://consultancy.example
        llm:
          model: claude-sonnet-5-5
          effort: medium
          max_tokens: 2048
          api_key_env: CONSULTANCY_KEY
        prompts:
          en: You are the Consultancy assistant.
    """
)


@pytest.fixture
def tenants_file(tmp_path, monkeypatch):
    """A two-tenant YAML file with its API keys present in the environment."""
    monkeypatch.setenv("STUDIO_KEY", "sk-studio")
    monkeypatch.setenv("CONSULTANCY_KEY", "sk-ant-consultancy")
    path = tmp_path / "tenants.yaml"
    path.write_text(TWO_TENANTS_YAML, encoding="utf-8")
    return path


@pytest.fixture
def two_tenant_registry(tenants_file):
    return load_tenants_file(tenants_file)


@pytest.fixture
def two_tenant_client(two_tenant_registry):
    """Test client for an app serving the two fixture tenants."""
    return TestClient(create_app(two_tenant_registry))


def chat_payload(*contents: str, locale: str = "en", site: str = None) -> dict:
    """Build a chat request body from alternating user/assistant turns."""
    messages = []
    for i, text in enumerate(contents):
        role = "user" if i % 2 == 0 else "assistant"
        messages.append({"role": role, "content": text})
    payload = {
        "session_id": "test-session",
        "messages": messages,
        "page_url": "https://example.com/",
        "locale": locale,
    }
    if site is not None:
        payload["site"] = site
    return payload
