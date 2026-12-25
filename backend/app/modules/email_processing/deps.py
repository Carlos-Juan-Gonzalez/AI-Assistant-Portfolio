"""Wiring of the email processing services (API and non-HTTP entry points).

build_* functions take plain objects so the worker builds the services the
same way as the API, from the same factories.
"""

from functools import cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import SessionFactoryDep, SettingsDep, provide_repository
from app.core.config import Settings
from app.integrations.gmail.client import GmailClient
from app.integrations.gmail.deps import GmailClientDep
from app.modules.email_processing.repository import (
    KeywordRuleRepository,
    TriageResultRepository,
)
from app.modules.email_processing.rules.store import KeywordProposalStore
from app.modules.email_processing.run_lock import TriageRunLock
from app.modules.email_processing.service import KeywordRulesService
from app.modules.email_processing.triage_service import TriageService

KeywordRuleRepositoryDep = Annotated[
    KeywordRuleRepository, Depends(provide_repository(KeywordRuleRepository))
]


@cache
def get_proposal_store() -> KeywordProposalStore:
    # PROVISIONAL: proposals live in memory, one store per process.
    return KeywordProposalStore()


def build_keyword_rules_service(
    rules: KeywordRuleRepository, config: Settings
) -> KeywordRulesService:
    return KeywordRulesService(
        rules,
        get_proposal_store(),
        internal_labels=[
            config.email_triage_trash_label,
            config.email_triage_review_label,
        ],
    )


def get_keyword_rules_service(
    rules: KeywordRuleRepositoryDep, config: SettingsDep
) -> KeywordRulesService:
    return build_keyword_rules_service(rules, config)


KeywordRulesServiceDep = Annotated[
    KeywordRulesService, Depends(get_keyword_rules_service)
]


def build_triage_service(
    session_factory: async_sessionmaker[AsyncSession],
    gmail: GmailClient,
    config: Settings,
) -> TriageService:
    return TriageService(
        gmail=gmail,
        rules=KeywordRuleRepository(session_factory),
        results=TriageResultRepository(session_factory),
        lock=TriageRunLock(session_factory),
        config=config,
    )


def get_triage_service(
    session_factory: SessionFactoryDep, gmail: GmailClientDep, config: SettingsDep
) -> TriageService:
    return build_triage_service(session_factory, gmail, config)


TriageServiceDep = Annotated[TriageService, Depends(get_triage_service)]
