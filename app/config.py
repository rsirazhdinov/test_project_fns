from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # В репозитории всегда плейсхолдер. Реальное значение — в локальном .env.
    soap_url: str = "http://localhost:19191/soap"
    database_url: str = "sqlite+aiosqlite:///./fns.db"

    soap_timeout_seconds: float = 10.0
    soap_max_attempts: int = 3

    get_message_poll_seconds: float = 5.0
    # Потолок числа опросов GetMessage — защита от бесконечного поллинга.
    get_message_max_polls: int = 120

    # 12 минут -> не больше 5 запросов статуса в час по одной заявке.
    status_poll_seconds: float = 720.0
    # Потолок числа опросов статуса заявки (около 2 суток при паузе 12 мин).
    status_max_polls: int = 240
    status_per_hour_limit: int = 5
    rate_limit_seconds: float = 5.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
