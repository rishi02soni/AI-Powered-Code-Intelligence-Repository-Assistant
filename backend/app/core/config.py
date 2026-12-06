from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    app_version: str = "0.1.0"
    environment: Literal["development", "test", "production"] = "development"
    data_dir: Path = Path("./data")
    database_url: str | None = None
    secret_key: SecretStr | None = None
    allowed_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://localhost:3000"]
    )
    redis_url: str | None = None
    token_expiry_minutes: int = Field(default=720, gt=0, le=43_200)
    demo_enabled: bool = False
    demo_archive_path: Path | None = None
    demo_rate_limit: int = Field(default=6, gt=0)
    github_api_timeout_seconds: float = Field(default=20, gt=0)
    github_rate_limit: int = Field(default=12, gt=0)
    github_webhook_secret: SecretStr | None = None
    ai_provider: Literal["local", "openai", "gemini"] = "local"
    embedding_provider: Literal["local", "openai", "gemini"] = "local"
    openai_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    openai_chat_model: str = "gpt-4.1-mini"
    gemini_chat_model: str = "gemini-2.5-flash"
    openai_embedding_model: str = "text-embedding-3-small"
    gemini_embedding_model: str = "gemini-embedding-001"
    embedding_timeout_seconds: float = Field(default=20, gt=0)
    llm_timeout_seconds: float = Field(default=20, gt=0)
    ai_rate_limit: int = Field(default=20, gt=0)
    static_dir: Path | None = None

    @model_validator(mode="after")
    def validate_production(self) -> "Settings":
        if self.environment == "production":
            if not self.database_url or not self.database_url.startswith("postgresql"):
                raise ValueError("Production requires a PostgreSQL DATABASE_URL")
            if not self.secret_key or len(self.secret_key.get_secret_value()) < 32:
                raise ValueError("Production requires SECRET_KEY with at least 32 characters")
            if not self.redis_url:
                raise ValueError("Production requires REDIS_URL for shared rate limits")
        return self

    @property
    def db_url(self) -> str:
        return self.database_url or f"sqlite:///{self.data_dir.resolve() / 'codeatlas.db'}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
