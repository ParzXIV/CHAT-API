"""Multi-tenant mode: configuration loading and per-request resolution."""

import textwrap

import pytest

from app.config import get_settings
from app.middleware import rate_limit as rl
from app.services import llm_service
from app.tenants import (
    DEFAULT_TENANT_ID,
    Tenant,
    TenantRegistry,
    implicit_registry,
    load_tenants_file,
    normalize_origin,
)
from tests.conftest import chat_payload
from tests.fakes import FakeClient


@pytest.fixture(autouse=True)
def fresh_rate_limiter(monkeypatch):
    """The studio tenant allows two requests per window; start each test clean."""
    monkeypatch.setattr(rl, "rate_limiter", rl.RateLimiter())


# ---------------------------------------------------------------------------
# Loading and validation
# ---------------------------------------------------------------------------


class TestLoadTenantsFile:
    def test_loads_both_tenants_and_default(self, two_tenant_registry):
        assert set(two_tenant_registry.ids) == {"studio", "consultancy"}
        assert two_tenant_registry.default.id == "studio"

    def test_api_keys_come_from_environment(self, two_tenant_registry):
        assert two_tenant_registry.by_id("studio").llm.api_key == "sk-studio"
        assert two_tenant_registry.by_id("consultancy").llm.api_key == "sk-ant-consultancy"

    def test_api_key_is_not_serialised(self, two_tenant_registry):
        dumped = two_tenant_registry.by_id("studio").model_dump()
        assert "api_key" not in dumped["llm"]
        assert dumped["llm"]["api_key_env"] == "STUDIO_KEY"

    def test_origins_are_normalised(self, two_tenant_registry):
        assert "https://studio.example" in two_tenant_registry.origins
        assert two_tenant_registry.by_origin("HTTPS://Studio.Example/") is two_tenant_registry.by_id("studio")

    def test_model_settings_per_tenant_with_deployment_defaults(self, two_tenant_registry):
        studio = two_tenant_registry.by_id("studio").llm
        consultancy = two_tenant_registry.by_id("consultancy").llm
        assert studio.model == "claude-haiku-5-5"
        assert studio.effort == get_settings().anthropic_effort
        assert studio.max_tokens == get_settings().max_tokens
        assert (consultancy.model, consultancy.effort, consultancy.max_tokens) == ("claude-sonnet-5-5", "medium", 2048)

    def test_model_defaults_to_the_deployment_setting(self, tmp_path, monkeypatch):
        monkeypatch.setenv("K", "x")
        monkeypatch.setattr(get_settings(), "anthropic_model", "model-from-settings")
        path = tmp_path / "t.yaml"
        path.write_text("tenants:\n  a: {origins: [https://a.example], llm: {api_key_env: K}}\n", encoding="utf-8")
        assert load_tenants_file(path).by_id("a").llm.model == "model-from-settings"

    def test_api_key_env_defaults_to_anthropic_api_key(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-default")
        path = tmp_path / "t.yaml"
        path.write_text("tenants:\n  a: {origins: [https://a.example]}\n", encoding="utf-8")
        assert load_tenants_file(path).by_id("a").llm.api_key == "sk-ant-default"

    def test_empty_key_variable_fails_loudly(self, tenants_file, monkeypatch):
        monkeypatch.setenv("CONSULTANCY_KEY", "")
        with pytest.raises(ValueError, match="CONSULTANCY_KEY"):
            load_tenants_file(tenants_file)

    def test_missing_file(self, tmp_path):
        with pytest.raises(ValueError, match="not found"):
            load_tenants_file(tmp_path / "nope.yaml")

    def test_duplicate_origin_rejected(self, tmp_path, monkeypatch):
        monkeypatch.setenv("K", "x")
        path = tmp_path / "t.yaml"
        path.write_text(
            textwrap.dedent(
                """
                tenants:
                  a: {origins: [https://same.example], llm: {model: m, api_key_env: K}}
                  b: {origins: [https://same.example], llm: {model: m, api_key_env: K}}
                """
            ),
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="claimed by both"):
            load_tenants_file(path)

    def test_unknown_default_rejected(self, tmp_path, monkeypatch):
        monkeypatch.setenv("K", "x")
        path = tmp_path / "t.yaml"
        path.write_text(
            "default: ghost\ntenants:\n  a: {origins: [https://a.example], llm: {model: m, api_key_env: K}}\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="ghost"):
            load_tenants_file(path)

    @pytest.mark.parametrize("provider", ["openai", "gemini", "pigeon"])
    def test_only_anthropic_is_a_valid_provider(self, tmp_path, monkeypatch, provider):
        monkeypatch.setenv("K", "x")
        path = tmp_path / "t.yaml"
        path.write_text(
            f"tenants:\n  weird: {{origins: [https://a.example], llm: {{provider: {provider}, model: m, api_key_env: K}}}}\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="'weird' is invalid"):
            load_tenants_file(path)

    def test_bad_effort_reported_with_tenant_id(self, tmp_path, monkeypatch):
        monkeypatch.setenv("K", "x")
        path = tmp_path / "t.yaml"
        path.write_text(
            "tenants:\n  a: {origins: [https://a.example], llm: {effort: turbo, api_key_env: K}}\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="'a' is invalid"):
            load_tenants_file(path)

    def test_placeholder_tenants_file_loads(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        registry = load_tenants_file("deployments/tenants.yaml")
        assert registry.ids == ["placeholder"]
        assert registry.default.llm.model == get_settings().anthropic_model


class TestImplicitRegistry:
    def test_mirrors_environment_settings(self):
        registry = implicit_registry()
        tenant = registry.default
        assert registry.ids == [DEFAULT_TENANT_ID]
        assert tenant.llm.provider == "anthropic"
        assert tenant.llm.model == get_settings().anthropic_model
        assert tenant.llm.api_key == "test-key"
        assert tenant.origins == ["https://example.com", "http://localhost:5173"]

    def test_prompt_falls_back_to_defaults(self):
        tenant = Tenant(id="x", name="x", llm={"model": "m"}, prompts={"en": "only en"})
        assert tenant.prompt("fr") == "only en"
        bare = Tenant(id="y", name="y", llm={"model": "m"})
        assert "assistant" in bare.prompt("en").lower()
        assert bare.prompt("fr") == bare.prompt("en")


def test_normalize_origin_rejects_bare_hosts():
    with pytest.raises(ValueError):
        normalize_origin("example.com")


# ---------------------------------------------------------------------------
# Resolution and per-tenant behaviour over HTTP
# ---------------------------------------------------------------------------


@pytest.fixture
def per_tenant_llm(monkeypatch):
    """A canned model per tenant, so replies reveal which tenant answered."""
    models = {}

    def fake_get_client(tenant, candidate=0):
        if tenant.id not in models:
            models[tenant.id] = FakeClient(f"reply from {tenant.id}")
        return models[tenant.id]

    monkeypatch.setattr(llm_service, "get_client", fake_get_client)
    return models


class TestResolution:
    def test_health_lists_tenants(self, two_tenant_client):
        body = two_tenant_client.get("/health").json()
        assert set(body["tenants"]) == {"studio", "consultancy"}
        assert body["model"] == get_settings().anthropic_model

    def test_origin_selects_tenant(self, two_tenant_client, per_tenant_llm):
        r = two_tenant_client.post("/chat", json=chat_payload("hi"), headers={"Origin": "https://consultancy.example"})
        assert r.status_code == 200
        assert r.json()["reply"] == "reply from consultancy"

    def test_explicit_site_wins_over_origin(self, two_tenant_client, per_tenant_llm):
        r = two_tenant_client.post(
            "/chat",
            json=chat_payload("hi", site="consultancy"),
            headers={"Origin": "https://studio.example"},
        )
        assert r.json()["reply"] == "reply from consultancy"

    def test_no_origin_uses_default(self, two_tenant_client, per_tenant_llm):
        r = two_tenant_client.post("/chat", json=chat_payload("hi"))
        assert r.json()["reply"] == "reply from studio"

    def test_unknown_site_is_404(self, two_tenant_client, per_tenant_llm):
        r = two_tenant_client.post("/chat", json=chat_payload("hi", site="nope"))
        assert r.status_code == 404
        assert r.json()["detail"] == "unknown site"

    def test_unclaimed_origin_is_403(self, two_tenant_client, per_tenant_llm):
        r = two_tenant_client.post("/chat", json=chat_payload("hi"), headers={"Origin": "https://evil.example"})
        assert r.status_code == 403

    def test_each_tenant_gets_its_own_prompt(self, two_tenant_client, per_tenant_llm, monkeypatch):
        seen = {}

        async def capture(messages, locale, tenant):
            seen[tenant.id] = llm_service.build_system_prompt(tenant, locale)
            return "ok"

        from app.routes import chat as chat_routes

        monkeypatch.setattr(chat_routes, "generate_response", capture)
        two_tenant_client.post("/chat", json=chat_payload("hi"), headers={"Origin": "https://studio.example"})
        two_tenant_client.post("/chat", json=chat_payload("hi"), headers={"Origin": "https://consultancy.example"})
        assert seen["studio"] == "You are the Studio assistant."
        assert seen["consultancy"] == "You are the Consultancy assistant."

    def test_cors_allow_list_is_the_union(self, two_tenant_client):
        for origin in ("https://studio.example", "https://consultancy.example", "http://localhost:5173"):
            r = two_tenant_client.options(
                "/chat/stream",
                headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
            )
            assert r.headers.get("access-control-allow-origin") == origin, origin
        r = two_tenant_client.options(
            "/chat/stream",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
        )
        assert "access-control-allow-origin" not in r.headers


class TestPerTenantLimits:
    def test_rate_limit_is_isolated_per_tenant(self, two_tenant_client, per_tenant_llm):
        ip = {"X-Forwarded-For": "203.0.113.9"}
        studio = {"Origin": "https://studio.example", **ip}
        consultancy = {"Origin": "https://consultancy.example", **ip}

        # studio allows 2 per window (tenant override)
        assert two_tenant_client.post("/chat", json=chat_payload("a"), headers=studio).status_code == 200
        assert two_tenant_client.post("/chat", json=chat_payload("a"), headers=studio).status_code == 200
        assert two_tenant_client.post("/chat", json=chat_payload("a"), headers=studio).status_code == 429
        # same IP, other tenant: its own budget (global default of 1000)
        assert two_tenant_client.post("/chat", json=chat_payload("a"), headers=consultancy).status_code == 200

    def test_input_length_override(self, two_tenant_client, per_tenant_llm):
        studio = {"Origin": "https://studio.example"}
        assert two_tenant_client.post("/chat", json=chat_payload("x" * 41), headers=studio).status_code == 400
        consultancy = {"Origin": "https://consultancy.example"}
        assert two_tenant_client.post("/chat", json=chat_payload("x" * 41), headers=consultancy).status_code == 200


class TestModelRouting:
    def test_each_tenant_calls_its_own_model_settings(self, two_tenant_client, per_tenant_llm):
        two_tenant_client.post("/chat", json=chat_payload("hi"), headers={"Origin": "https://studio.example"})
        two_tenant_client.post("/chat", json=chat_payload("hi"), headers={"Origin": "https://consultancy.example"})
        studio, consultancy = per_tenant_llm["studio"].calls[0], per_tenant_llm["consultancy"].calls[0]
        assert (studio["model"], studio["max_tokens"]) == ("claude-haiku-5-5", get_settings().max_tokens)
        assert (consultancy["model"], consultancy["max_tokens"]) == ("claude-sonnet-5-5", 2048)
        assert consultancy["output_config"] == {"effort": "medium"}
