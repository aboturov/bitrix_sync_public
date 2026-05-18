from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Bitrix Sync Telegram Bot"
    app_env: str = "development"
    port: int = 8081

    database_url: str = "postgresql+asyncpg://bitrix_sync:bitrix_sync@postgres:5432/bitrix_sync"

    telegram_bot_token: str = ""
    telegram_group_id: str = ""
    telegram_webhook_secret: str = ""

    bitrix_rest_base_url: str = ""
    bitrix_poll_interval_seconds: int = 30
    bitrix_self_user_id: str = ""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
