from collections.abc import Sequence
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.modules.email_processing.deps import (
    DecisionServiceDep,
    KeywordRulesServiceDep,
    TriageServiceDep,
)
from app.modules.email_processing.models import (
    KeywordRuleGroup,
    PendingDecision,
    TriageResult,
)
from app.modules.email_processing.schemas import (
    DecisionPage,
    DecisionRead,
    DecisionResolution,
    DecisionSource,
    DecisionStatus,
    KeywordGroupCreate,
    KeywordGroupRead,
    KeywordGroupUpdate,
    SignalsAdd,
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


@keyword_rules_router.post("/{group_id}/signals", response_model=KeywordGroupRead)
async def add_signals(
    group_id: int, data: SignalsAdd, service: KeywordRulesServiceDep
) -> KeywordRuleGroup:
    """All or nothing: a signal already in the group (same type and value) -> 409."""
    return await service.add_signals(group_id, data.signals)


@keyword_rules_router.delete(
    "/{group_id}/signals/{signal_id}", response_model=KeywordGroupRead
)
async def remove_signal(
    group_id: int, signal_id: int, service: KeywordRulesServiceDep
) -> KeywordRuleGroup:
    """Removing the last signal leaves the group empty and inactive."""
    return await service.remove_signal(group_id, signal_id)


# --- Triage ----------------------------------------------------------------------------

triage_router = APIRouter(prefix="/triage", tags=["triage"])


@triage_router.post("/run", response_model=TriageRunReport)
async def run_triage(
    data: TriageRunRequest, service: TriageServiceDep
) -> TriageRunReport:
    """Triage over Gmail messages: keyword rules, then the agent if it is enabled.

    With `dry_run=false`, the rules are applied only if
    EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS is true, and what the agent path decides
    only if EMAIL_TRIAGE_APPLY_AGENT_ACTIONS is true; `dry_run_forced` tells
    when a real run was refused by the settings. `agent` reports the agent
    path, also when Claude was not available: the rules are applied anyway.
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


# --- Pending decisions ------------------------------------------------------------------


@triage_router.get("/decisions", response_model=DecisionPage)
async def list_decisions(
    service: DecisionServiceDep,
    status_: Annotated[DecisionStatus | None, Query(alias="status")] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> DecisionPage:
    """Questions the agent left for you, newest first."""
    return await service.search(status_, offset=offset, limit=limit)


@triage_router.get("/decisions/{decision_id}", response_model=DecisionRead)
async def get_decision(
    decision_id: int, service: DecisionServiceDep
) -> PendingDecision:
    return await service.get(decision_id)


@triage_router.post("/decisions/{decision_id}/resolve", response_model=DecisionRead)
async def resolve_decision(
    decision_id: int, data: DecisionResolution, service: DecisionServiceDep
) -> PendingDecision:
    """Answer a pending decision, once (409 if it is already closed).

    Applied in Gmail only if EMAIL_TRIAGE_APPLY_AGENT_ACTIONS is true;
    `resolution_dry_run` tells. 404 if the email no longer exists, 409 if you
    moved it: in both cases the decision stays pending.
    """
    return await service.resolve(decision_id, data)
