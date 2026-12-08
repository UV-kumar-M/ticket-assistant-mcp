"""Typed application configuration loaded from the environment and ``.env``."""

from __future__ import annotations

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Security-sensitive settings supplied via environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    secret_key: SecretStr
    database_url: str = "sqlite:///./tickets.db"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=30, gt=0)
    cors_origins: list[str] = [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ]
    groq_api_key: SecretStr | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    ai_timeout_seconds: float = Field(default=12.0, gt=0)
    assistant_max_steps: int = Field(default=8, ge=1, le=20)
    assistant_approval_ttl_seconds: int = Field(default=600, gt=0)

    @field_validator("cors_origins")
    @classmethod
    def reject_wildcard_origins(cls, value: list[str]) -> list[str]:
        """Reject wildcard origins because credentials are always allowed."""
        if "*" in value:
            raise ValueError(
                "cors_origins may not contain '*' when credentials are enabled"
            )
        return value


settings = Settings()
