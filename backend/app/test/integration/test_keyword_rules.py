from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from app.modules.email_processing.exceptions import (
    DuplicateKeyword,
    KeywordProposalAlreadyResolved,
    KeywordProposalNotFound,
)
from app.modules.email_processing.repository import KeywordRuleRepository
from app.modules.email_processing.rules.store import KeywordProposalStore
from app.modules.email_processing.schemas import KeywordChangeRequest, ProposalStatus
from app.modules.email_processing.service import KeywordRulesService
from app.modules.email_processing.tools import build_keyword_tools

RULES = "/api/v1/keyword-rules"


async def create_group(client: AsyncClient, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"label": "invoice", "keywords": ["factura", "pago"]}
    response = await client.post(RULES, json=payload | overrides)
    assert response.status_code == 201, response.text
    return response.json()


# --- CRUD ------------------------------------------------------------------------------------


async def test_create_list_get_update_delete(client: AsyncClient) -> None:
    created = await create_group(client, fields=["subject"], min_matches=2)
    assert created["fields"] == ["subject"] and created["is_active"] is True
    assert [kw["keyword"] for kw in created["keywords"]] == ["factura", "pago"]

    await create_group(client, label="Meeting", keywords=["Reunión"])
    listed = (await client.get(RULES)).json()
    assert [g["label"] for g in listed] == ["invoice", "Meeting"]
    assert listed[1]["keywords"][0]["normalized_keyword"] == "reunion"

    group_id = created["id"]
    assert (await client.get(f"{RULES}/{group_id}")).json()["label"] == "invoice"

    updated = await client.patch(
        f"{RULES}/{group_id}",
        json={"label": "bills", "min_matches": 1, "is_active": False},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["label"] == "bills" and updated.json()["is_active"] is False
    inactive = (await client.get(RULES, params={"active": "false"})).json()
    assert [g["label"] for g in inactive] == ["bills"]

    assert (await client.delete(f"{RULES}/{group_id}")).status_code == 204
    assert (await client.get(f"{RULES}/{group_id}")).status_code == 404
    assert (await client.delete(f"{RULES}/{group_id}")).status_code == 404


async def test_labels_are_unique_ignoring_case(client: AsyncClient) -> None:
    await create_group(client, label="Invoice")
    response = await client.post(RULES, json={"label": "INVOICE", "keywords": ["x"]})
    assert response.status_code == 409
    assert response.json()["error"] == "KeywordGroupLabelConflict"

    other = await create_group(client, label="other", keywords=["y"])
    renamed = await client.patch(f"{RULES}/{other['id']}", json={"label": "invoice"})
    assert renamed.status_code == 409


@pytest.mark.parametrize(
    "payload",
    [
        {"label": "x", "keywords": ["a"], "min_matches": 0},
        {"label": "x", "keywords": ["a"], "fields": []},
        {"label": "x", "keywords": ["a"], "fields": ["headers"]},
        {"label": "   ", "keywords": ["a"]},
    ],
)
async def test_invalid_payloads_are_422(
    client: AsyncClient, payload: dict[str, Any]
) -> None:
    assert (await client.post(RULES, json=payload)).status_code == 422


@pytest.mark.parametrize(
    "payload",
    [
        {"label": "INBOX", "keywords": ["a"]},  # Gmail system label
        {"label": "category_promotions", "keywords": ["a"]},
        {"label": "Assistant/Review", "keywords": ["a"]},  # triage's own label
        {"label": "x", "keywords": [], "is_active": True},  # empty must be inactive
        {"label": "x", "keywords": ["a"], "min_matches": 2},  # could never match
    ],
)
async def test_domain_validation_is_400(
    client: AsyncClient, payload: dict[str, Any]
) -> None:
    response = await client.post(RULES, json=payload)
    assert response.status_code == 400, response.text
    assert response.json()["error"] == "InvalidKeywordGroup"


# --- Keywords and normalization ----------------------------------------------------------------


@pytest.mark.parametrize("duplicate", ["FACTURA", "Fáctura", "  factura  "])
async def test_same_keyword_with_other_case_or_accents_is_409(
    client: AsyncClient, duplicate: str
) -> None:
    group = await create_group(client)
    response = await client.post(
        f"{RULES}/{group['id']}/keywords", json={"keywords": ["recibo", duplicate]}
    )
    assert response.status_code == 409
    assert response.json()["error"] == "DuplicateKeyword"
    # All or nothing: "recibo" was not added either.
    keywords = (await client.get(f"{RULES}/{group['id']}")).json()["keywords"]
    assert [kw["keyword"] for kw in keywords] == ["factura", "pago"]


async def test_duplicates_inside_one_request_are_409(client: AsyncClient) -> None:
    response = await client.post(
        RULES, json={"label": "x", "keywords": ["Envío", "envio"]}
    )
    assert response.status_code == 409


async def test_unique_constraint_is_enforced_by_the_database(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = KeywordRuleRepository(session_factory)
    group = await repository.create_group(
        label="security",
        fields=["subject"],
        min_matches=1,
        is_active=True,
        keywords=["Código de verificación"],
    )
    with pytest.raises(DuplicateKeyword):
        await repository.add_keywords(group.id, ["codigo  DE verificacion"])


async def test_add_and_remove_keywords(client: AsyncClient) -> None:
    group = await create_group(client)
    added = await client.post(
        f"{RULES}/{group['id']}/keywords", json={"keywords": ["Recibo"]}
    )
    assert [kw["keyword"] for kw in added.json()["keywords"]] == [
        "factura",
        "pago",
        "Recibo",
    ]

    keyword_id = added.json()["keywords"][0]["id"]
    removed = await client.delete(f"{RULES}/{group['id']}/keywords/{keyword_id}")
    assert removed.status_code == 200
    assert [kw["keyword"] for kw in removed.json()["keywords"]] == ["pago", "Recibo"]
    assert (
        await client.delete(f"{RULES}/{group['id']}/keywords/{keyword_id}")
    ).status_code == 404
    assert (
        await client.post(f"{RULES}/999/keywords", json={"keywords": ["a"]})
    ).status_code == 404


async def test_removing_the_last_keyword_deactivates_the_group(
    client: AsyncClient,
) -> None:
    group = await create_group(client, keywords=["factura"])
    keyword_id = group["keywords"][0]["id"]

    emptied = (
        await client.delete(f"{RULES}/{group['id']}/keywords/{keyword_id}")
    ).json()
    assert emptied["keywords"] == [] and emptied["is_active"] is False

    reactivate = await client.patch(f"{RULES}/{group['id']}", json={"is_active": True})
    assert reactivate.status_code == 400
    await client.post(f"{RULES}/{group['id']}/keywords", json={"keywords": ["recibo"]})
    reactivate = await client.patch(f"{RULES}/{group['id']}", json={"is_active": True})
    assert reactivate.status_code == 200 and reactivate.json()["is_active"] is True


async def test_removal_below_min_matches_is_rejected(client: AsyncClient) -> None:
    group = await create_group(client, min_matches=2)
    keyword_id = group["keywords"][0]["id"]
    response = await client.delete(f"{RULES}/{group['id']}/keywords/{keyword_id}")
    assert response.status_code == 400
    assert len((await client.get(f"{RULES}/{group['id']}")).json()["keywords"]) == 2


async def test_empty_group_can_be_created_inactive(client: AsyncClient) -> None:
    group = await create_group(client, keywords=[], is_active=False)
    assert group["keywords"] == [] and group["is_active"] is False


async def test_active_snapshot_excludes_inactive_groups(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await create_group(client)
    await create_group(client, label="meeting", keywords=["reunión"], is_active=False)
    rules = await KeywordRuleRepository(session_factory).list_active_rules()
    assert [(r.label, r.keywords) for r in rules] == [("invoice", ("factura", "pago"))]
    assert rules[0].id is not None


async def test_rule_changes_are_logged(client: AsyncClient) -> None:
    with capture_logs() as logs:
        group = await create_group(client)
        await client.patch(f"{RULES}/{group['id']}", json={"min_matches": 2})
        await client.post(
            f"{RULES}/{group['id']}/keywords", json={"keywords": ["recibo"]}
        )
        await client.delete(
            f"{RULES}/{group['id']}/keywords/{group['keywords'][0]['id']}"
        )
        await client.delete(f"{RULES}/{group['id']}")
    assert [e["event"] for e in logs if e["event"].startswith("keyword_rules.")] == [
        "keyword_rules.group.created",
        "keyword_rules.group.updated",
        "keyword_rules.keywords.added",
        "keyword_rules.keywords.removed",
        "keyword_rules.group.deleted",
    ]


# --- Proposals (in memory) applied to the rules in the database -------------------------------


@pytest.fixture
async def rules_service(
    session_factory: async_sessionmaker[AsyncSession],
) -> KeywordRulesService:
    repository = KeywordRuleRepository(session_factory)
    await repository.create_group(
        label="invoice",
        fields=["subject", "body"],
        min_matches=1,
        is_active=True,
        keywords=["factura", "pago"],
    )
    return KeywordRulesService(repository, KeywordProposalStore())


async def keywords_of(service: KeywordRulesService, label: str) -> list[str]:
    groups = {g.label: g for g in await service.list_groups()}
    return [kw.keyword for kw in groups[label].keywords]


async def test_proposal_is_not_applied_until_approved(
    rules_service: KeywordRulesService,
) -> None:
    proposal = rules_service.propose(
        KeywordChangeRequest(
            label="invoice", add=["Recibo", "FACTURA"], remove=["Pago"]
        ),
        proposed_by="agent:test",
    )
    assert await keywords_of(rules_service, "invoice") == ["factura", "pago"]
    assert await rules_service.preview(proposal) == ["factura", "Recibo"]

    group = await rules_service.approve(proposal.id)

    assert group is not None
    assert [kw.keyword for kw in group.keywords] == ["factura", "Recibo"]
    assert rules_service.list_proposals() == []
    assert rules_service.get_proposal(proposal.id).status == ProposalStatus.APPROVED


async def test_reject_and_double_resolution(rules_service: KeywordRulesService) -> None:
    proposal = rules_service.propose(
        KeywordChangeRequest(label="invoice", add=["cobro"]), proposed_by="agent:test"
    )
    rules_service.reject(proposal.id)
    assert await keywords_of(rules_service, "invoice") == ["factura", "pago"]
    with pytest.raises(KeywordProposalAlreadyResolved):
        await rules_service.approve(proposal.id)
    with pytest.raises(KeywordProposalNotFound):
        await rules_service.approve("missing")


async def test_approve_creates_groups_and_leaves_emptied_ones_inactive(
    rules_service: KeywordRulesService,
) -> None:
    new = rules_service.propose(
        KeywordChangeRequest(label="travel", add=["vuelo"]), proposed_by="a"
    )
    empty = rules_service.propose(
        KeywordChangeRequest(label="invoice", remove=["factura", "pago"]),
        proposed_by="a",
    )
    created = await rules_service.approve(new.id)
    emptied = await rules_service.approve(empty.id)

    assert created is not None and created.is_active
    assert emptied is not None and emptied.keywords == [] and not emptied.is_active
    assert [r.label for r in await rules_service.list_rules()] == ["travel"]


async def test_propose_tool_only_creates_a_proposal(
    rules_service: KeywordRulesService,
) -> None:
    list_tool, propose_tool = build_keyword_tools(
        rules_service, proposed_by="agent:test"
    )

    listed = await list_tool.handler({})
    result = await propose_tool.handler(
        {"label": "invoice", "add": ["cobro"], "reason": "x"}
    )
    invalid = await propose_tool.handler({"label": "invoice", "reason": "nada"})

    assert "factura, pago" in listed["content"][0]["text"]
    assert "pending user approval" in result["content"][0]["text"]
    assert invalid["is_error"] is True
    assert await keywords_of(rules_service, "invoice") == ["factura", "pago"]
    [proposal] = rules_service.list_proposals()
    assert proposal.add == ["cobro"] and proposal.proposed_by == "agent:test"
