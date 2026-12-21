from collections.abc import Sequence
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.modules.email_processing.deps import KeywordRulesServiceDep, TriageServiceDep
from app.modules.email_processing.models import KeywordRuleGroup, TriageResult
from app.modules.email_processing.schemas import (
    DecisionSource,
    KeywordGroupCreate,
    KeywordGroupRead,
    KeywordGroupUpdate,
    KeywordsAdd,
    TriageResultFilters,
    TriageResultPage,
    TriageResultRead,
    TriageRunReport,
    TriageRunRequest,
    TriageStatus,
)

# --- Keyword rule groups ---------------------------------------------------------------

keyword_rules_router = APIRouter(prefix="/keyword-rules", tags=["keyword-rules"])


@keyword_rules_router.get("", response_model=list[KeywordGroupRead])
async def list_keyword_groups(
    service: KeywordRulesServiceDep, active: bool | None = None
) -> Sequence[KeywordRuleGroup]:
    return await service.list_groups(active=active)


@keyword_rules_router.post(
    "", response_model=KeywordGroupRead, status_code=status.HTTP_201_CREATED
)
async def create_keyword_group(
    data: KeywordGroupCreate, service: KeywordRulesServiceDep
) -> KeywordRuleGroup:
    return await service.create_group(data)


@keyword_rules_router.get("/{group_id}", response_model=KeywordGroupRead)
async def get_keyword_group(
    group_id: int, service: KeywordRulesServiceDep
) -> KeywordRuleGroup:
    return await service.get_group(group_id)


@keyword_rules_router.patch("/{group_id}", response_model=KeywordGroupRead)
async def update_keyword_group(
    group_id: int, data: KeywordGroupUpdate, service: KeywordRulesServiceDep
) -> KeywordRuleGroup:
    return await service.update_group(group_id, data)


@keyword_rules_router.delete("/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_keyword_group(group_id: int, service: KeywordRulesServiceDep) -> None:
    await service.delete_group(group_id)


@keyword_rules_router.post("/{group_id}/keywords", response_model=KeywordGroupRead)
async def add_keywords(
    group_id: int, data: KeywordsAdd, service: KeywordRulesServiceDep
) -> KeywordRuleGroup:
    """All or nothing: a keyword already in the group (ignoring case and accents) -> 409."""
    return await service.add_keywords(group_id, data.keywords)


@keyword_rules_router.delete(
    "/{group_id}/keywords/{keyword_id}", response_model=KeywordGroupRead
)
async def remove_keyword(
    group_id: int, keyword_id: int, service: KeywordRulesServiceDep
) -> KeywordRuleGroup:
    """Removing the last keyword leaves the group empty and inactive."""
    return await service.remove_keyword(group_id, keyword_id)


# --- Triage ----------------------------------------------------------------------------

triage_router = APIRouter(prefix="/triage", tags=["triage"])


@triage_router.post("/run", response_model=TriageRunReport)
async def run_triage(
    data: TriageRunRequest, service: TriageServiceDep
) -> TriageRunReport:
    """Keyword-only triage over Gmail messages.

    Dry run unless `dry_run=false` AND EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS is
    true; `dry_run_forced` tells when a real run was refused by the setting.
    """
    return await service.run(
        limit=data.limit,
        query=data.query,
        labels=data.labels,
        dry_run=data.dry_run,
        reprocess=data.reprocess,
    )


@triage_router.get("/results", response_model=TriageResultPage)
async def list_triage_results(
    service: TriageServiceDep,
    status_: Annotated[TriageStatus | None, Query(alias="status")] = None,
    source: DecisionSource | None = None,
    category: str | None = None,
    dry_run: bool | None = None,
    batch_id: str | None = None,
    gmail_id: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> TriageResultPage:
    filters = TriageResultFilters(
        status=status_,
        source=source,
        category=category,
        dry_run=dry_run,
        batch_id=batch_id,
        gmail_id=gmail_id,
        date_from=date_from,
        date_to=date_to,
    )
    return await service.search_results(filters, offset=offset, limit=limit)


@triage_router.get("/results/{result_id}", response_model=TriageResultRead)
async def get_triage_result(result_id: int, service: TriageServiceDep) -> TriageResult:
    return await service.get_result(result_id)
