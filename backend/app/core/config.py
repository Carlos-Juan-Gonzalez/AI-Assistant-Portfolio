from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Personal AI"
    app_env: str = "development"
    debug: bool = False
    log_level: str = "INFO"
    # console: readable, coloured (development). json: one JSON object per line.
    log_format: Literal["console", "json"] = "console"
    # Agent activity is also written to <log_dir>/agents.jsonl (rotating).
    # None disables the file; stdout always gets every log.
    log_dir: Path | None = Path("../logs")
    log_file_max_bytes: int = 10 * 1024 * 1024
    log_file_backup_count: int = 5

    api_host: str = "0.0.0.0"
    api_port: int = 8000
    # Browser origins allowed to call the API (CORS). JSON list in the env, e.g.
    # CORS_ORIGINS='["http://localhost:5173"]'. Default: the local Vite dev server.
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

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

    # Email triage (keyword rules first, then the classification agent).
    # Below this confidence the agent's decision is not applied: the email
    # only gets the review label.
    email_triage_min_confidence: float = 0.7
    # "Trash" pending user approval. Gmail reserves the name "Trash" for its
    # system label, so a nested user label is used instead.
    email_triage_trash_label: str = "Assistant/Trash"
    email_triage_review_label: str = "Assistant/Review"
    # Each agent classification is a Claude Code subprocess: keep it low.
    email_triage_concurrency: int = 3
    email_triage_max_turns: int = 8
    # false (default): every triage run is a dry run, whatever the request asks:
    # results are stored with the changes they WOULD make and Gmail is only read.
    # true: runs apply their changes in Gmail unless the request asks for dry_run.
    email_triage_apply_keyword_actions: bool = False
    # Times the worker tries an email that keeps failing before leaving it in INBOX.
    email_triage_max_attempts: int = Field(default=3, ge=1)

    # Worker loop (python -m app.worker.main): minutes between the end of one
    # pass and the start of the next.
    worker_triage_interval_minutes: int = Field(default=15, ge=1)

    @field_validator("cors_origins")
    @classmethod
    def _no_wildcard_origin(cls, origins: list[str]) -> list[str]:
        if "*" in origins:
            raise ValueError("CORS_ORIGINS must list explicit origins, not '*'")
        return [origin.rstrip("/") for origin in origins]

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required values come from env/.env


settings = get_settings()
