"""Languages are isolated: English is the core, everything else lives in dedicated files."""

import re
import shutil
from pathlib import Path

import pytest

from app import languages
from app.languages import DEFAULT_LOCALE, DEFAULT_PROMPT_ZH, DEFAULT_PROMPTS, SUPPORTED_LOCALES, resolve_locale
from app.routes import widget as widget_routes
from app.tenants import LlmConfig, Tenant
from tests.conftest import chat_payload

CJK = re.compile("[　-〿一-鿿＀-￯]")
APP = Path(__file__).resolve().parent.parent / "app"

# The only files in app/ allowed to contain Chinese text.
LANGUAGE_FILES = {"app/languages.py", "app/widget/languages/zh.js"}


class TestSeparation:
    def test_chinese_text_lives_only_in_language_files(self):
        found = set()
        for path in APP.rglob("*"):
            if path.suffix in (".py", ".js", ".html", ".yaml", ".md") and CJK.search(path.read_text(encoding="utf-8")):
                found.add(str(path.relative_to(APP.parent)).replace("\\", "/"))
        assert found == LANGUAGE_FILES

    def test_every_supported_language_has_a_server_and_a_widget_file(self):
        for code in SUPPORTED_LOCALES:
            if code == DEFAULT_LOCALE:
                continue
            assert code in DEFAULT_PROMPTS, f"no default prompt for {code} in app/languages.py"
            assert (APP / "widget" / "languages" / f"{code}.js").exists(), f"no widget file for {code}"


class TestResolveLocale:
    @pytest.mark.parametrize("value,expected", [
        ("en", "en"), ("EN", "en"), ("en-US", "en"), ("zh", "zh"), ("zh-CN", "zh"), ("zh_TW", "zh"),
        ("fr", "en"), ("", "en"), (None, "en"), ("klingon", "en"),
    ])
    def test_maps_to_a_supported_language(self, value, expected):
        assert resolve_locale(value) == expected


class TestTenantPrompts:
    def _tenant(self, **prompts):
        return Tenant(id="t", name="t", llm=LlmConfig(), prompts=prompts)

    def test_tenants_own_prompt_wins(self):
        assert self._tenant(en="EN", zh="ZH").prompt("zh-CN") == "ZH"

    def test_falls_back_to_the_tenants_english_prompt(self):
        assert self._tenant(en="only en").prompt("zh") == "only en"

    def test_falls_back_to_the_built_in_default_for_that_language(self):
        assert self._tenant().prompt("zh") == DEFAULT_PROMPT_ZH

    def test_unsupported_language_gets_english(self):
        assert self._tenant(en="EN", zh="ZH").prompt("fr") == "EN"


class TestApi:
    def test_chinese_request_uses_the_chinese_prompt(self, client, fake_llm):
        sent = fake_llm("ok")
        assert client.post("/chat", json=chat_payload("你好", locale="zh")).status_code == 200
        assert sent.calls[0]["system"][0]["text"] == DEFAULT_PROMPT_ZH

    def test_unsupported_language_is_rejected(self, client):
        assert client.post("/chat", json=chat_payload("hi", locale="fr")).status_code == 422

    def test_schema_follows_the_supported_list(self, client, fake_llm, monkeypatch):
        fake_llm("ok")
        monkeypatch.setattr(languages, "SUPPORTED_LOCALES", ("en",))
        import app.models.schemas as schemas
        monkeypatch.setattr(schemas, "SUPPORTED_LOCALES", ("en",))
        assert client.post("/chat", json=chat_payload("hi", locale="zh")).status_code == 422


class TestWidgetBundle:
    def test_language_files_come_before_the_core_script(self, client):
        script = client.get("/widget.js").text
        assert script.index("registry.zh") < script.index("document.currentScript")
        assert "在线咨询" in script

    def test_core_widget_file_has_no_chinese(self):
        assert not CJK.search((APP / "widget" / "widget.js").read_text(encoding="utf-8"))

    def test_without_language_files_the_widget_is_english_only(self, client, tmp_path, monkeypatch):
        copy = tmp_path / "widget"
        shutil.copytree(APP / "widget", copy)
        for f in (copy / "languages").glob("*.js"):
            f.unlink()
        monkeypatch.setattr(widget_routes, "WIDGET_DIR", copy)
        widget_routes._asset.cache_clear()
        try:
            script = client.get("/widget.js").text
        finally:
            widget_routes._asset.cache_clear()
        assert "Chat with us" in script
        assert not CJK.search(script)
        assert "registry.zh" not in script
