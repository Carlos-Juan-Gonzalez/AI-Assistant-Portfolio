from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api.deps import SessionDep
from app.api.errors import register_exception_handlers
from app.api.v1.router import api_router
from app.core.config import Settings, settings
from app.core.logging import get_logger, setup_logging
from app.db.session import create_engine_and_session_factory
from app.integrations.claude_agent.client import ClaudeAgentClient
from app.integrations.gmail.client import create_gmail_client
from app.modules.email_processing.dev_page import dev_router

log = get_logger(__name__)


def _lifespan(
    config: Settings,
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        setup_logging()

        engine, session_factory = create_engine_and_session_factory(config.database_url)
        app.state.engine = engine
        app.state.session_factory = session_factory

        # Shared HTTP client; the token is loaded on the first Gmail call,
        # so the app starts even if secrets/token.json does not exist yet.
        http = httpx.AsyncClient(timeout=httpx.Timeout(30.0))
        app.state.gmail_client = create_gmail_client(http, config)

        # Starts no subprocess: each user conversation opens its own via connect().
        token, api_key = config.claude_code_oauth_token, config.anthropic_api_key
        app.state.claude_agent = ClaudeAgentClient(
            oauth_token=token.get_secret_value() if token else None,
            api_key=api_key.get_secret_value() if api_key else None,
            data_dir=config.claude_agent_data_dir,
            model=config.claude_agent_model,
        )

        log.info(
            "api.started",
            app_env=config.app_env,
            log_format=config.log_format,
            claude_agent_configured=bool(token or api_key),
            triage_applies_to_gmail=config.email_triage_apply_keyword_actions,
        )

        yield

        await http.aclose()
        await engine.dispose()
        log.info("api.stopped")

    return lifespan


async def health() -> dict[str, str]:
    return {"status": "ok"}


async def health_db(session: SessionDep) -> dict[str, str]:
    await session.execute(text("SELECT 1"))
    return {"status": "ok"}


def create_app(config: Settings = settings) -> FastAPI:
    app = FastAPI(title=config.app_name, debug=config.debug, lifespan=_lifespan(config))

    # Browser clients (web frontend) on other origins. Explicit origins only, never
    # "*"; no credentials until auth exists.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    register_exception_handlers(app)
    app.include_router(api_router, prefix="/api/v1")
    app.add_api_route("/health", health, methods=["GET"], tags=["health"])
    app.add_api_route("/health/db", health_db, methods=["GET"], tags=["health"])

    # Development-only HTML page to review triage results (out of OpenAPI).
    # In any other environment the route does not exist at all.
    if config.app_env == "development":
        app.include_router(dev_router)
    return app


app = create_app()
