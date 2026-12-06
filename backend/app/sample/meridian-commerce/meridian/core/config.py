from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MERIDIAN_")

    release: str = "0.1.0"
    database_url: str = "sqlite:///./meridian.db"
    token_secret: SecretStr
    token_issuer: str = "meridian-commerce"
    token_lifetime_seconds: int = 900


settings = Settings()
