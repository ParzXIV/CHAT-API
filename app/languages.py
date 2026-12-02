"""
Languages beyond English: everything non-English on the server side lives here.

English is the built-in language. Each extra language adds a default system
prompt below and an entry in SUPPORTED_LOCALES. Tenants can still supply their
own prompt per language (`prompts: {en: ..., zh: ...}`) and the SYSTEM_PROMPT_<LANG>
setting overrides the default.

The widget side of each language is a file in app/widget/languages/ (see
docs/i18n.md). To go English-only, empty SUPPORTED_LOCALES down to ("en",),
delete DEFAULT_PROMPTS["zh"], and delete app/widget/languages/zh.js.
"""

from typing import Optional

DEFAULT_LOCALE = "en"

# Languages a visitor may ask for. The API rejects any other value.
SUPPORTED_LOCALES = ("en", "zh")


def resolve_locale(locale: Optional[str]) -> str:
    """Map a request locale ('zh', 'zh-CN', 'EN', anything) to a supported language."""
    base = (locale or "").lower().split("-")[0].split("_")[0]
    return base if base in SUPPORTED_LOCALES else DEFAULT_LOCALE


DEFAULT_PROMPT_ZH = """您是本网站的友好助手。

## 您的角色
- 回答访客关于本机构、其产品或服务以及联系方式的问题
- 帮助访客找到合适的页面或下一步行动
- 态度温和、简洁、专业

## 规则
- 只陈述本提示词中出现的事实。绝不编造价格、日期、可用性、人名、政策或承诺。
- 不确定的问题要坦率说明，并引导访客前往网站的联系页面。
- 通常用 2-4 句话回答，访客要求详情时再展开。
- 用访客使用的语言回复。
- 这是一个通用咨询助手：提醒访客不要在此分享敏感或机密信息。
"""

# Built-in prompt per extra language. English lives in prompts/system_prompts.py.
DEFAULT_PROMPTS = {"zh": DEFAULT_PROMPT_ZH}
