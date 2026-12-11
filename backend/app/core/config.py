
from functools import lru_cache
from pathlib import Path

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

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required values come from env/.env


settings = get_settings()
