"""
Application configuration from environment variables.
"""

from pydantic_settings import BaseSettings
from typing import Literal, Optional
from functools import lru_cache


class Settings(BaseSettings):
    """Application configuration loaded from environment variables."""

    # App Identity (customize for your project)
    app_name: str = "CHAT-API"
    app_description: str = "Reusable AI-powered chat assistant backend"

    # Multi-tenant mode: path to a tenants YAML file (see deployments/tenants.yaml).
    # Unset = one implicit tenant built from the variables below.
    tenants_file: Optional[str] = None

    # LLM (Anthropic Claude via the official `anthropic` SDK).
    # The key lives only in the environment. The model name is configuration,
    # never hard-coded in logic; tenants may override it in their own config.
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-haiku-5-5"
    # Thinking depth. Claude Haiku 5.5 thinks by default and thinking tokens
    # count against MAX_TOKENS, so chat replies use a low effort.
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"

    # Custom System Prompt (optional - overrides default)
    # Can be a string or path to a file
    system_prompt_en: Optional[str] = None
    system_prompt_zh: Optional[str] = None  # one per extra language, see app/languages.py
    system_prompt_file: Optional[str] = None  # Path to prompts JSON file

    # Generation Settings
    # Upper bound for one reply, thinking included. Claude Haiku 5.5 rejects
    # non-default sampling parameters, so there is no temperature setting.
    max_tokens: int = 1024

    # Rate Limiting
    rate_limit_requests: int = 20
    rate_limit_window: int = 60  # seconds

    # Cost Protection
    max_input_length: int = 500  # Max characters per user message
    max_messages_per_session: int = 20  # Max messages in conversation
    max_context_messages: int = 10  # Only send last N messages to LLM

    # CORS Configuration (customize for your frontend domains)
    cors_origins: str = "http://localhost:5173,http://localhost:3000"

    # Server Configuration
    app_env: str = "production"
    log_level: str = "INFO"
    host: str = "127.0.0.1"  # containers set HOST=0.0.0.0 explicitly
    port: int = 8080

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse CORS origins into a list (supports comma or semicolon separator)."""
        # Support both comma and semicolon as separators (semicolon for Cloud Run)
        origins = self.cors_origins.replace(";", ",")
        return [origin.strip() for origin in origins.split(",") if origin.strip()]

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        extra = "ignore"


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
