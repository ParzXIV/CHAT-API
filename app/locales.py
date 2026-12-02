"""
Languages: the list of languages the bot supports, and where extra ones plug in.

English is the only language right now. The machinery for more is kept so a
language can be added later without restructuring (see docs/i18n.md): each extra
language adds a default system prompt in DEFAULT_PROMPTS, an entry in
SUPPORTED_LOCALES, and a widget label file in app/widget/locales/. Tenants can
also supply their own prompt per language (`prompts: {en: ..., <code>: ...}`).

A Chinese version existed and was removed; it is in git history (commit 4038d83).
"""

from typing import Optional

DEFAULT_LOCALE = "en"

# Languages a visitor may ask for. The API rejects any other value.
SUPPORTED_LOCALES = ("en",)

# Built-in prompt for each language other than English. English lives in
# app/prompts/system_prompts.py.
DEFAULT_PROMPTS: dict[str, str] = {}


def resolve_locale(locale: Optional[str]) -> str:
    """Map a request locale ('en', 'EN', 'en-US', anything) to a supported language."""
    base = (locale or "").lower().split("-")[0].split("_")[0]
    return base if base in SUPPORTED_LOCALES else DEFAULT_LOCALE
