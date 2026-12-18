from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api.deps import SessionDep
from app.api.errors import register_exception_handlers
from app.api.v1.router import api_router
from app.core.config import settings
from app.core.logging import get_logger, setup_logging
from app.db.session import create_engine_and_session_factory
from app.integrations.claude_agent.client import ClaudeAgentClient
from app.integrations.gmail.auth import GmailTokenManager
from app.integrations.gmail.client import GmailClient

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()

    engine, session_factory = create_engine_and_session_factory(settings.database_url)
    app.state.engine = engine
    app.state.session_factory = session_factory

    # Shared HTTP client; the token is loaded on the first Gmail call,
    # so the app starts even if secrets/token.json does not exist yet.
    http = httpx.AsyncClient(timeout=httpx.Timeout(30.0))
    tokens = GmailTokenManager(
        credentials_file=settings.gmail_credentials_file,
        token_file=settings.gmail_token_file,
        http=http,
    )
    app.state.gmail_client = GmailClient(http=http, tokens=tokens)

    # Starts no subprocess: each user conversation opens its own via connect().
    token, api_key = settings.claude_code_oauth_token, settings.anthropic_api_key
    app.state.claude_agent = ClaudeAgentClient(
        oauth_token=token.get_secret_value() if token else None,
        api_key=api_key.get_secret_value() if api_key else None,
        data_dir=settings.claude_agent_data_dir,
        model=settings.claude_agent_model,
    )

    log.info(
        "api.started",
        app_env=settings.app_env,
        log_format=settings.log_format,
        claude_agent_configured=bool(token or api_key),
    )

    yield

    await http.aclose()
    await engine.dispose()
    log.info("api.stopped")


app = FastAPI(
    title=settings.app_name,
    debug=settings.debug,
    lifespan=lifespan,
)

# Browser clients (web frontend) on other origins. Explicit origins only, never
# "*"; no credentials until auth exists.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)
register_exception_handlers(app)
app.include_router(api_router, prefix="/api/v1")


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/db", tags=["health"])
async def health_db(session: SessionDep) -> dict[str, str]:
    await session.execute(text("SELECT 1"))
    return {"status": "ok"}
