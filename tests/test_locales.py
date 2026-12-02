"""English is the only language; the hooks for adding another stay working."""

import re
import shutil
from pathlib import Path

import pytest

from app.locales import DEFAULT_LOCALE, SUPPORTED_LOCALES, resolve_locale
from app.routes import widget as widget_routes
from tests.conftest import chat_payload

CJK = re.compile("[　-〿一-鿿＀-￯]")
APP = Path(__file__).resolve().parent.parent / "app"


def test_english_is_the_only_supported_language():
    assert SUPPORTED_LOCALES == (DEFAULT_LOCALE,) == ("en",)


def test_no_chinese_text_in_the_app():
    for path in APP.rglob("*"):
        if path.suffix in (".py", ".js", ".html", ".yaml", ".md"):
            assert not CJK.search(path.read_text(encoding="utf-8")), path


@pytest.mark.parametrize("value", ["en", "EN", "en-US", "zh", "zh-CN", "fr", "", None, "klingon"])
def test_every_locale_resolves_to_english(value):
    assert resolve_locale(value) == "en"


class TestApi:
    def test_english_request_works(self, client, fake_llm):
        fake_llm("ok")
        assert client.post("/chat", json=chat_payload("hi", locale="en")).status_code == 200

    @pytest.mark.parametrize("locale", ["zh", "fr"])
    def test_other_languages_are_rejected(self, client, locale):
        assert client.post("/chat", json=chat_payload("hi", locale=locale)).status_code == 422


class TestWidgetBundle:
    def test_widget_is_english_only_with_no_language_button_data(self, client):
        script = client.get("/widget.js").text
        assert "Chat with us" in script
        assert not CJK.search(script)

    def test_a_language_file_dropped_into_the_folder_is_bundled_first(self, client, tmp_path, monkeypatch):
        copy = tmp_path / "widget"
        shutil.copytree(APP / "widget", copy)
        (copy / "locales" / "xx.js").write_text("/* xx language file */", encoding="utf-8")
        monkeypatch.setattr(widget_routes, "WIDGET_DIR", copy)
        widget_routes._asset.cache_clear()
        try:
            script = client.get("/widget.js").text
        finally:
            widget_routes._asset.cache_clear()
        assert script.index("xx language file") < script.index("document.currentScript")
