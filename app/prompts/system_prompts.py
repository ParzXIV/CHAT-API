"""
System prompts for the chat assistant.

Resolution order:
1. SYSTEM_PROMPT_FILE: path to a JSON file shaped {"en": "...", "<lang>": "..."}
2. SYSTEM_PROMPT_EN / SYSTEM_PROMPT_<LANG> environment variables
3. The generic English default below, and the defaults of other languages in app/languages.py

Per-site prompts live in deployment configs (see deployments/), not here.
"""

import json
import logging
from pathlib import Path
from functools import lru_cache

from app.config import get_settings
from app.languages import DEFAULT_PROMPTS, SUPPORTED_LOCALES, resolve_locale

logger = logging.getLogger(__name__)

DEFAULT_PROMPT_EN = """You are the friendly assistant for this website.

## Your Role
- Answer visitors' questions about the organisation, its offerings and how to get in touch
- Help visitors find the right page or the right next step
- Be warm, concise and professional

## Rules
- Only state facts that appear in this prompt. Never invent prices, dates, availability, names, policies or guarantees.
- If you do not know something, say so and point the visitor to the site's contact page.
- Keep answers to 2-4 sentences unless the visitor asks for detail.
- Reply in the language the visitor writes in.
- This is a general-inquiry assistant: remind visitors not to share sensitive or confidential information here.
"""


@lru_cache
def load_prompts() -> dict:
    """
    Load system prompts from configuration.

    Returns:
        Dict with an entry per supported language containing prompt strings
    """
    settings = get_settings()
    prompts = {}

    # Try loading from file first
    if settings.system_prompt_file:
        try:
            file_path = Path(settings.system_prompt_file)
            if file_path.exists():
                with open(file_path, 'r', encoding='utf-8') as f:
                    prompts = json.load(f)
                    logger.info(f"Loaded prompts from file: {file_path}")
                    return prompts
        except Exception as e:
            logger.warning(f"Failed to load prompts from file: {e}")

    # Try environment variables
    if settings.system_prompt_en:
        prompts['en'] = settings.system_prompt_en
        logger.info("Loaded EN prompt from environment variable")

    for code in SUPPORTED_LOCALES:
        if code != 'en' and getattr(settings, f"system_prompt_{code}", None):
            prompts[code] = getattr(settings, f"system_prompt_{code}")
            logger.info(f"Loaded {code.upper()} prompt from environment variable")

    # Fall back to generic defaults
    if 'en' not in prompts:
        prompts['en'] = DEFAULT_PROMPT_EN
    for code, text in DEFAULT_PROMPTS.items():
        prompts.setdefault(code, text)

    return prompts


def get_system_prompt(locale: str) -> str:
    """
    Get the appropriate system prompt based on locale.

    Args:
        locale: Language locale ('en', 'zh', 'zh-CN', ...); unsupported values mean English

    Returns:
        System prompt string in the requested language
    """
    prompts = load_prompts()
    code = resolve_locale(locale)
    return prompts.get(code) or prompts.get('en', DEFAULT_PROMPT_EN)
