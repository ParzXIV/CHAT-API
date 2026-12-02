"""Model fallback: try the next configured Claude model when the current one fails early."""

import pytest

from app.models.schemas import ChatMessage
from app.services import llm_service
from app.services.llm_service import generate_response, generate_response_stream, should_fall_back
from app.tenants import LlmConfig, Tenant, load_tenants_file
from tests.fakes import ApiError, FakeClient


def tenant_with(n_candidates: int) -> Tenant:
    llm = LlmConfig(model="primary", api_key="k", max_tokens=100, effort="low")
    fallbacks = [
        LlmConfig(model=f"backup{i}", api_key="k", max_tokens=100, effort="low") for i in range(1, n_candidates)
    ]
    return Tenant(id="t", name="t", llm=llm, fallbacks=fallbacks, prompts={"en": "p"})


@pytest.fixture
def clients(monkeypatch):
    """Install a list of clients as the tenant's candidates and record which were used."""
    used = []

    def install(*candidates):
        def fake_get_client(tenant, candidate=0):
            used.append(candidate)
            return candidates[candidate]

        monkeypatch.setattr(llm_service, "get_client", fake_get_client)
        return used

    return install


HISTORY = [ChatMessage(role="user", content="hi")]


async def collect(gen):
    return "".join([t async for t in gen])


class TestShouldFallBack:
    @pytest.mark.parametrize("error", [
        ApiError("Overloaded", status_code=529),
        ApiError("rate limited", status_code=429),
        ApiError("upstream", status_code=502),
        ApiError("Your credit balance is too low"),
        ApiError("model: not found"),
        ApiError("Connection error"),
        ApiError("Request timed out"),
    ])
    def test_retryable(self, error):
        assert should_fall_back(error) is True

    @pytest.mark.parametrize("error", [
        ApiError("invalid request", status_code=400),
        ApiError("invalid x-api-key", status_code=401),
        ApiError("permission_error"),
        ApiError("invalid_request_error: bad schema"),
        ValueError("something unrelated"),
    ])
    def test_not_retryable(self, error):
        assert should_fall_back(error) is False


class TestStreaming:
    async def test_falls_back_on_retryable_error(self, clients):
        used = clients(FakeClient(error=ApiError("Overloaded", status_code=529)), FakeClient("from backup"))
        assert await collect(generate_response_stream(HISTORY, "en", tenant_with(2))) == "from backup"
        assert used == [0, 1]

    async def test_fallback_uses_the_fallback_models_name(self, clients):
        second = FakeClient("from backup")
        clients(FakeClient(error=ApiError("Overloaded", status_code=529)), second)
        await collect(generate_response_stream(HISTORY, "en", tenant_with(2)))
        assert second.calls[0]["model"] == "backup1"

    async def test_no_fallback_on_non_retryable_error(self, clients):
        used = clients(FakeClient(error=ApiError("bad request", status_code=400)), FakeClient("never"))
        with pytest.raises(ApiError, match="bad request"):
            await collect(generate_response_stream(HISTORY, "en", tenant_with(2)))
        assert used == [0]

    async def test_no_fallback_after_first_token(self, clients):
        clients(
            FakeClient(chunks=["t0 ", "t1 ", "t2 "], error=ApiError("overloaded", status_code=529), tokens_before_failure=2),
            FakeClient("never"),
        )
        received = []
        with pytest.raises(ApiError):
            async for t in generate_response_stream(HISTORY, "en", tenant_with(2)):
                received.append(t)
        assert received == ["t0 ", "t1 "]

    async def test_exhausted_chain_raises_last_error(self, clients):
        used = clients(
            FakeClient(error=ApiError("overloaded a", status_code=529)),
            FakeClient(error=ApiError("rate b", status_code=429)),
            FakeClient(error=ApiError("overloaded c", status_code=529)),
        )
        with pytest.raises(ApiError, match="overloaded c"):
            await collect(generate_response_stream(HISTORY, "en", tenant_with(3)))
        assert used == [0, 1, 2]

    async def test_single_candidate_unchanged(self, clients):
        used = clients(FakeClient(error=ApiError("overloaded", status_code=529)))
        with pytest.raises(ApiError):
            await collect(generate_response_stream(HISTORY, "en", tenant_with(1)))
        assert used == [0]


class TestNonStreaming:
    async def test_falls_back(self, clients):
        used = clients(FakeClient(error=ApiError("quota", status_code=429)), FakeClient("backup answer"))
        assert await generate_response(HISTORY, "en", tenant_with(2)) == "backup answer"
        assert used == [0, 1]

    async def test_non_retryable_raises(self, clients):
        clients(FakeClient(error=ApiError("invalid", status_code=400)), FakeClient("never"))
        with pytest.raises(ApiError, match="invalid"):
            await generate_response(HISTORY, "en", tenant_with(2))


class TestConfig:
    def test_fallback_keys_resolved_and_required(self, tmp_path, monkeypatch):
        monkeypatch.setenv("PRIMARY_KEY", "p")
        monkeypatch.setenv("BACKUP_KEY", "b")
        path = tmp_path / "t.yaml"
        path.write_text(
            "tenants:\n  a:\n    origins: [https://a.example]\n"
            "    llm: {model: m1, api_key_env: PRIMARY_KEY}\n"
            "    fallbacks:\n      - {model: m2, api_key_env: BACKUP_KEY, max_tokens: 2048}\n",
            encoding="utf-8",
        )
        tenant = load_tenants_file(path).by_id("a")
        assert [c.model for c in tenant.llm_candidates] == ["m1", "m2"]
        assert tenant.fallbacks[0].api_key == "b"
        assert tenant.fallbacks[0].max_tokens == 2048

        monkeypatch.setenv("BACKUP_KEY", "")
        with pytest.raises(ValueError, match="BACKUP_KEY"):
            load_tenants_file(path)

    def test_clients_cached_per_candidate(self, monkeypatch):
        built = []
        monkeypatch.setattr(llm_service, "build_client", lambda config: built.append(config.model) or object())
        llm_service.clear_llm_cache()
        t = tenant_with(2)
        a1, a2, b1 = llm_service.get_client(t, 0), llm_service.get_client(t, 0), llm_service.get_client(t, 1)
        assert a1 is a2 and a1 is not b1
        assert built == ["primary", "backup1"]
