from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OVAS_", env_file=".env", extra="ignore")

    api_url: str = "http://localhost:8000"
    internal_key: str = "dev-internal-key-change-me"

    # Voice provider adapters (voice/1.0.0 FR-4, T-3); defaults are the compose services.
    stt_url: str = "http://stt-whisper:8003"
    tts_url: str = "http://tts-kokoro:8002"


@lru_cache
def get_settings() -> Settings:
    return Settings()
