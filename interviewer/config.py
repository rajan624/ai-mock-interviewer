from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./interviewer.db"
    redis_url: str = ""  # empty => in-memory session store (single process only)
    jwt_secret: str = "change-me-please-use-a-long-random-string"
    jwt_expire_minutes: int = 720

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    gemini_fallback_model: str = "gemini-3.6-flash"  # used when the primary returns 429/5xx
    llm_timeout_seconds: float = 20

    max_follow_ups: int = 1
    durations: list[int] = [10, 15, 30, 45]  # minutes the user can pick
    interviewer_name: str = "Neha"
    max_resume_mb: int = 5


@lru_cache
def get_settings() -> Settings:
    return Settings()
