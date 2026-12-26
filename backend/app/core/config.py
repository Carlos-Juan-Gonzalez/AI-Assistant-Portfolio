from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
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
    # Emails with signs of prompt injection: they never reach the agent.
    email_triage_quarantine_label: str = "Assistant/Quarantine"

    # Classification agent, for the emails no keyword rule matches.
    # false (default): those emails go straight to review.
    email_triage_agent_enabled: bool = False
    # Like email_triage_apply_keyword_actions, only for what the agent path
    # decides: agent, quarantine and the user's answers to pending decisions.
    email_triage_apply_agent_actions: bool = False
    # Independent of claude_agent_model.
    email_triage_agent_model: str = "claude-haiku-5-5"
    email_triage_agent_effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"
    # One email, from starting Claude Code to its answer. Below the worker's
    # stop_grace_period, so a stop can wait for the calls in progress.
    email_triage_agent_timeout_seconds: float = Field(default=45.0, gt=0)
    # Per run; the unmatched emails above it go to review without the agent.
    email_triage_max_agent_calls_per_run: int = Field(default=50, ge=0)
    # Categories for the agent besides the labels of the active rule groups.
    email_triage_agent_extra_categories: list[str] = ["Personal", "Newsletters"]
    # The agent only proposes these actions: each one waits for the user.
    email_triage_actions_requiring_approval: list[
        Literal["keep", "archive", "spam", "trash"]
    ] = ["spam", "trash"]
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

    @property
    def email_triage_internal_labels(self) -> tuple[str, ...]:
        """Labels triage uses for itself: never a category nor a rule label."""
        return (
            self.email_triage_trash_label,
            self.email_triage_review_label,
            self.email_triage_quarantine_label,
        )

    @model_validator(mode="after")
    def _distinct_triage_labels(self) -> Self:
        internal = {label.casefold() for label in self.email_triage_internal_labels}
        if len(internal) != len(self.email_triage_internal_labels):
            raise ValueError("the trash, review and quarantine labels must differ")
        for name in self.email_triage_agent_extra_categories:
            if not name.strip() or name.casefold() in internal:
                raise ValueError(f"{name!r} cannot be a triage category")
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required values come from env/.env


settings = get_settings()
