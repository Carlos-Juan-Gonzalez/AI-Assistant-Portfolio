
from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Personal AI"
    app_env: str = "development"
    debug: bool = False
    log_level: str = "INFO"

    api_host: str = "0.0.0.0"
    api_port: int = 8000

    database_url: str
    # Optional; integration tests derive it from database_url when unset.
    test_database_url: str | None = None

    # Paths relative to the directory the app is started from (backend/).
    gmail_credentials_file: Path = Path("../secrets/credentials.json")
    gmail_token_file: Path = Path("../secrets/token.json")

    # Claude Agent SDK auth: set one. If both are set, the subscription token wins.
    # Token from `claude setup-token` (Pro/Max subscription).
    claude_code_oauth_token: SecretStr | None = None
    # Claude Console API key (pay-as-you-go API billing).
    anthropic_api_key: SecretStr | None = None
    # Agent config + per-user workspaces and session transcripts.
    claude_agent_data_dir: Path = Path("../data/claude_agent")
    # None = Claude Code's default model for the subscription.
    claude_agent_model: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required values come from env/.env


settings = get_settings()
