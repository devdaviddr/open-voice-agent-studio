from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OVAS_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://ovas:ovas@localhost:5432/ovas"
    runtime_url: str = "http://localhost:8100"
    tts_url: str = "http://localhost:8002"
    stt_url: str = "http://localhost:8003"
    # Browser origins allowed to make state-changing requests (MVP FR-3).
    allowed_origins: list[str] = ["http://localhost:5173"]
    # Set true behind HTTPS so the session cookie is only sent over TLS.
    cookie_secure: bool = False
    session_idle_days: int = 14
    # Encrypts stored secrets (LLM API keys). Required before saving any secret.
    secret_key: str | None = None
    # Shared with the runtime: signs session tokens and guards /internal endpoints.
    internal_key: str = "dev-internal-key-change-me"
    # Where browsers reach the runtime (the web proxy forwards /rt to it).
    runtime_public_path: str = "/rt"
    # LLM used until the workspace owner configures one in Settings.
    default_llm_url: str = "http://localhost:11434/v1"
    default_llm_model: str = "qwen3.5:9b"
    default_llm_reasoning_effort: str | None = "none"
    # Knowledge base embeddings (MVP FR-15): downloaded on first use into the cache dir.
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_cache_dir: str | None = None
    # Voice FR-11 (T-11): a TURN relay the browser reaches over TCP, for hosts that forward only
    # TCP into containers (macOS with Colima). The compose `turn` service shares this secret; unset
    # means no relay and plain host ICE. turn_public_host is what the browser dials (default: the
    # host it used to reach the studio).
    turn_secret: str | None = None
    turn_public_host: str | None = None
    turn_port: int = 3478
    turn_credential_ttl_seconds: int = 3600
    # Voice FR-7 (T-7): where session recording WAVs are stored on the API host;
    # the recordings.path column is relative to this directory (mount a volume).
    recordings_dir: str = "data/recordings"
    # Hosts and IP ranges tools may call even though they are private (spec/tools FR-14).
    tool_allowed_hosts: list[str] = []
    # Run the background job worker inside the API process.
    job_worker: bool = True
    # Reference-stack FR-3: send the workspace LLM one tiny request at startup.
    llm_warmup: bool = True
    # OAuth connections (spec/integrations, ADR-0022). The redirect URI each workspace registers
    # with its OAuth app; unset means <first allowed origin>/api/v1/connections/callback.
    oauth_redirect_url: str | None = None
    # Provider endpoints. Defaults are the real services; tests and e2e point them at a fake.
    google_authorize_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    google_token_url: str = "https://oauth2.googleapis.com/token"
    google_userinfo_url: str = "https://openidconnect.googleapis.com/v1/userinfo"
    # Hosts a Google-connected tool may call ("*." matches any subdomain).
    google_api_hosts: list[str] = ["*.googleapis.com"]
    # Test/e2e only: send connected Google calls here instead (scheme://host[:port]; path and
    # query are kept). The host lock still checks the tool's own URL against google_api_hosts.
    google_api_base_url: str | None = None
    notion_authorize_url: str = "https://api.notion.com/v1/oauth/authorize"
    notion_token_url: str = "https://api.notion.com/v1/oauth/token"
    notion_api_hosts: list[str] = ["api.notion.com"]
    notion_version: str = "2022-06-28"
    # Test/e2e only, like google_api_base_url.
    notion_api_base_url: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
