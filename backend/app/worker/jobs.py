"""Background jobs, reusable by the future worker loop (not implemented yet).

Each job builds its dependencies from the same factories as the API lifespan
(engine/session factory, shared httpx client, GmailClient) and the same
module wiring (app.modules.<m>.deps), then disposes of them.
"""

from collections.abc import Sequence

import httpx

from app.core.config import Settings, settings
from app.db.session import create_engine_and_session_factory
from app.integrations.gmail.client import create_gmail_client
from app.modules.email_processing.deps import build_triage_service
from app.modules.email_processing.schemas import TriageRunReport


async def run_email_triage(
    *,
    limit: int = 20,
    query: str | None = None,
    labels: Sequence[str] = ("INBOX",),
    dry_run: bool = True,
    reprocess: bool = False,
    config: Settings = settings,
) -> TriageRunReport:
    """One keyword-only triage run (see TriageService.run).

    Dry run unless dry_run=False AND EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS=true.
    """
    engine, session_factory = create_engine_and_session_factory(config.database_url)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as http:
            service = build_triage_service(
                session_factory, create_gmail_client(http, config), config
            )
            return await service.run(
                limit=limit,
                query=query,
                labels=labels,
                dry_run=dry_run,
                reprocess=reprocess,
            )
    finally:
        await engine.dispose()
