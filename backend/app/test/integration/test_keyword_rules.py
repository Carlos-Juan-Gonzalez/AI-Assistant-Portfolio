from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from app.modules.email_processing.exceptions import (
    DuplicateSignal,
    KeywordProposalAlreadyResolved,
    KeywordProposalNotFound,
)
from app.modules.email_processing.repository import KeywordRuleRepository
from app.modules.email_processing.rules.store import KeywordProposalStore
from app.modules.email_processing.schemas import (
    KeywordChangeRequest,
    ProposalStatus,
    Signal,
    SignalStrength,
)
from app.modules.email_processing.service import KeywordRulesService
from app.modules.email_processing.tools import build_keyword_tools
from app.test.integration.conftest import text_signals

RULES = "/api/v1/keyword-rules"
WEAK_SENDER = {"type": "sender", "strength": "weak", "value": "shop.test"}


def signals(*values: str) -> list[Signal]:
    return [Signal.model_validate(s) for s in text_signals(*values)]


def values(group: dict[str, Any]) -> list[str]:
    return [s["value"] for s in group["signals"]]


async def create_group(client: AsyncClient, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "label": "invoice",
        "signals": text_signals("factura", "pago"),
    }
    response = await client.post(RULES, json=payload | overrides)
    assert response.status_code == 201, response.text
    return response.json()


# --- CRUD ------------------------------------------------------------------------------------


async def test_create_list_get_update_delete(client: AsyncClient) -> None:
    created = await create_group(client)
    assert created["priority"] == 10 and created["is_active"] is True
    assert values(created) == ["factura", "pago"]

    meeting = await create_group(
        client, label="Meeting", signals=[*text_signals("Reunión"), WEAK_SENDER]
    )
    assert meeting["priority"] == 20  # after the existing groups
    text, sender = meeting["signals"]
    assert (text["type"], text["strength"]) == ("text", "strong")
    assert text["normalized_value"] == "reunion"
    assert (sender["type"], sender["strength"]) == ("sender", "weak")

    # Listed in priority order; ties by id.
    await create_group(client, label="First", priority=5)
    await create_group(client, label="Tie", priority=10)
    listed = (await client.get(RULES)).json()
    assert [g["label"] for g in listed] == ["First", "invoice", "Tie", "Meeting"]

    group_id = created["id"]
    assert (await client.get(f"{RULES}/{group_id}")).json()["label"] == "invoice"

    updated = await client.patch(
        f"{RULES}/{group_id}",
        json={"label": "bills", "priority": 1, "is_active": False},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["label"] == "bills" and updated.json()["priority"] == 1
    inactive = (await client.get(RULES, params={"active": "false"})).json()
    assert [g["label"] for g in inactive] == ["bills"]

    assert (await client.delete(f"{RULES}/{group_id}")).status_code == 204
    assert (await client.get(f"{RULES}/{group_id}")).status_code == 404
    assert (await client.delete(f"{RULES}/{group_id}")).status_code == 404


async def test_labels_are_unique_ignoring_case(client: AsyncClient) -> None:
    await create_group(client, label="Invoice")
    response = await client.post(
        RULES, json={"label": "INVOICE", "signals": text_signals("x")}
    )
    assert response.status_code == 409
    assert response.json()["error"] == "KeywordGroupLabelConflict"

    other = await create_group(client, label="other", keywords=["y"])
    renamed = await client.patch(f"{RULES}/{other['id']}", json={"label": "invoice"})
    assert renamed.status_code == 409


@pytest.mark.parametrize(
    "payload",
    [
        {"label": "x", "signals": text_signals("a"), "priority": 0},
        {"label": "x", "signals": text_signals("  ")},
        {"label": "x", "signals": text_signals("a", strength="medium")},
        {"label": "x", "signals": [WEAK_SENDER | {"type": "subject"}]},
        {"label": "x", "signals": [WEAK_SENDER | {"value": "not a domain"}]},
        {"label": "   ", "signals": text_signals("a")},
    ],
)
async def test_invalid_payloads_are_422(
    client: AsyncClient, payload: dict[str, Any]
) -> None:
    assert (await client.post(RULES, json=payload)).status_code == 422


@pytest.mark.parametrize(
    "payload",
    [
        {"label": "INBOX", "signals": text_signals("a")},  # Gmail system label
        {"label": "category_promotions", "signals": text_signals("a")},
        {
            "label": "Assistant/Review",
            "signals": text_signals("a"),
        },  # triage's own label
        {"label": "x", "signals": [], "is_active": True},  # empty must be inactive
        {"label": "x", "signals": [WEAK_SENDER]},  # could never match
    ],
)
async def test_domain_validation_is_400(
    client: AsyncClient, payload: dict[str, Any]
) -> None:
    response = await client.post(RULES, json=payload)
    assert response.status_code == 400, response.text
    assert response.json()["error"] == "InvalidKeywordGroup"


# --- Signals and normalization -----------------------------------------------------------------


@pytest.mark.parametrize("duplicate", ["FACTURA", "Fáctura", "  factura  "])
async def test_same_text_with_other_case_or_accents_is_409(
    client: AsyncClient, duplicate: str
) -> None:
    group = await create_group(client)
    response = await client.post(
        f"{RULES}/{group['id']}/signals",
        json={"signals": text_signals("recibo", duplicate, strength="weak")},
    )
    assert response.status_code == 409
    assert response.json()["error"] == "DuplicateSignal"
    # All or nothing: "recibo" was not added either.
    current = (await client.get(f"{RULES}/{group['id']}")).json()
    assert values(current) == ["factura", "pago"]


async def test_duplicates_inside_one_request_are_409(client: AsyncClient) -> None:
    response = await client.post(
        RULES, json={"label": "x", "signals": text_signals("Envío", "envio")}
    )
    assert response.status_code == 409


async def test_unique_constraint_is_enforced_by_the_database(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = KeywordRuleRepository(session_factory)
    group = await repository.create_group(
        label="security",
        is_active=True,
        signals=signals("Código de verificación"),
    )
    with pytest.raises(DuplicateSignal):
        await repository.add_signals(group.id, signals("codigo  DE verificacion"))


async def test_add_and_remove_signals(client: AsyncClient) -> None:
    group = await create_group(client)
    url = f"{RULES}/{group['id']}/signals"
    added = (await client.post(url, json={"signals": text_signals("Recibo")})).json()
    assert values(added) == ["factura", "pago", "Recibo"]

    signal_id = added["signals"][0]["id"]
    removed = await client.delete(f"{url}/{signal_id}")
    assert removed.status_code == 200
    assert values(removed.json()) == ["pago", "Recibo"]
    assert (await client.delete(f"{url}/{signal_id}")).status_code == 404
    missing = await client.post(
        f"{RULES}/999/signals", json={"signals": text_signals("a")}
    )
    assert missing.status_code == 404


async def test_removing_the_last_signal_deactivates_the_group(
    client: AsyncClient,
) -> None:
    group = await create_group(client, signals=text_signals("factura"))
    url = f"{RULES}/{group['id']}"
    emptied = (await client.delete(f"{url}/signals/{group['signals'][0]['id']}")).json()
    assert emptied["signals"] == [] and emptied["is_active"] is False

    assert (await client.patch(url, json={"is_active": True})).status_code == 400
    await client.post(f"{url}/signals", json={"signals": text_signals("recibo")})
    reactivated = await client.patch(url, json={"is_active": True})
    assert reactivated.status_code == 200 and reactivated.json()["is_active"] is True


async def test_active_group_cannot_be_left_unable_to_match(client: AsyncClient) -> None:
    group = await create_group(client, signals=[*text_signals("factura"), WEAK_SENDER])
    url = f"{RULES}/{group['id']}"
    response = await client.delete(f"{url}/signals/{group['signals'][0]['id']}")
    assert response.status_code == 400
    assert values((await client.get(url)).json()) == ["factura", "shop.test"]


async def test_empty_group_can_be_created_inactive(client: AsyncClient) -> None:
    group = await create_group(client, signals=[], is_active=False)
    assert group["signals"] == [] and group["is_active"] is False


async def test_active_snapshot_excludes_inactive_groups(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await create_group(client)
    await create_group(client, label="meeting", is_active=False)
    rules = await KeywordRuleRepository(session_factory).list_active_rules()
    assert [(r.label, r.priority, list(r.signals)) for r in rules] == [
        ("invoice", 10, signals("factura", "pago"))
    ]
    assert rules[0].id is not None


async def test_rule_changes_are_logged_without_values(client: AsyncClient) -> None:
    sender = {"type": "sender", "strength": "strong", "value": "someone@private.test"}
    with capture_logs() as logs:
        group = await create_group(client)
        url = f"{RULES}/{group['id']}"
        await client.patch(url, json={"priority": 2})
        await client.post(f"{url}/signals", json={"signals": [sender]})
        await client.delete(f"{url}/signals/{group['signals'][0]['id']}")
        await client.delete(url)
    events = [e for e in logs if e["event"].startswith("keyword_rules.")]
    assert [e["event"] for e in events] == [
        "keyword_rules.group.created",
        "keyword_rules.group.updated",
        "keyword_rules.signals.added",
        "keyword_rules.signals.removed",
        "keyword_rules.group.deleted",
    ]
    assert events[2]["signals"] == {"sender": 1}
    assert "private.test" not in repr(logs)


# --- Proposals (in memory) applied to the rules in the database -------------------------------


@pytest.fixture
async def rules_service(
    session_factory: async_sessionmaker[AsyncSession],
) -> KeywordRulesService:
    repository = KeywordRuleRepository(session_factory)
    await repository.create_group(
        label="invoice",
        is_active=True,
        signals=signals("factura", "pago"),
    )
    return KeywordRulesService(repository, KeywordProposalStore())


async def signals_of(service: KeywordRulesService, label: str) -> list[str]:
    groups = {g.label: g for g in await service.list_groups()}
    return [s.value for s in groups[label].signals]


async def test_proposal_is_not_applied_until_approved(
    rules_service: KeywordRulesService,
) -> None:
    weak_factura = signals("FACTURA")[0].model_copy(
        update={"strength": SignalStrength.WEAK}
    )
    proposal = rules_service.propose(
        KeywordChangeRequest(
            label="invoice",
            add=[*signals("Recibo"), weak_factura],
            remove=signals("Pago"),
        ),
        proposed_by="agent:test",
    )
    assert await signals_of(rules_service, "invoice") == ["factura", "pago"]
    preview = [(s.value, s.strength) for s in await rules_service.preview(proposal)]
    # A signal that already exists only changes its strength.
    assert preview == [("factura", "weak"), ("Recibo", "strong")]

    group = await rules_service.approve(proposal.id)

    assert group is not None
    assert [(s.value, s.strength) for s in group.signals] == preview
    assert rules_service.list_proposals() == []
    assert rules_service.get_proposal(proposal.id).status == ProposalStatus.APPROVED


async def test_reject_and_double_resolution(rules_service: KeywordRulesService) -> None:
    proposal = rules_service.propose(
        KeywordChangeRequest(label="invoice", add=signals("cobro")),
        proposed_by="agent:test",
    )
    rules_service.reject(proposal.id)
    assert await signals_of(rules_service, "invoice") == ["factura", "pago"]
    with pytest.raises(KeywordProposalAlreadyResolved):
        await rules_service.approve(proposal.id)
    with pytest.raises(KeywordProposalNotFound):
        await rules_service.approve("missing")


async def test_approve_creates_groups_and_leaves_emptied_ones_inactive(
    rules_service: KeywordRulesService,
) -> None:
    new = rules_service.propose(
        KeywordChangeRequest(label="travel", add=signals("vuelo")), proposed_by="a"
    )
    empty = rules_service.propose(
        KeywordChangeRequest(label="invoice", remove=signals("factura", "pago")),
        proposed_by="a",
    )
    created = await rules_service.approve(new.id)
    emptied = await rules_service.approve(empty.id)

    assert created is not None and created.is_active and created.priority == 20
    assert emptied is not None and emptied.signals == [] and not emptied.is_active
    assert [r.label for r in await rules_service.list_rules()] == ["travel"]


async def test_propose_tool_only_creates_a_proposal(
    rules_service: KeywordRulesService,
) -> None:
    list_tool, propose_tool = build_keyword_tools(
        rules_service, proposed_by="agent:test"
    )
    sender = {"type": "sender", "strength": "strong", "value": "someone@private.test"}

    with capture_logs() as logs:
        listed = await list_tool.handler({})
        result = await propose_tool.handler(
            {"label": "invoice", "add": [sender], "reason": "x"}
        )
        empty = await propose_tool.handler({"label": "invoice", "reason": "nada"})
        invalid = await propose_tool.handler(
            {"label": "x", "add": [sender | {"value": "A <someone@private.test>"}]}
        )

    assert "strong text 'factura', strong text 'pago'" in listed["content"][0]["text"]
    assert "pending user approval" in result["content"][0]["text"]
    assert empty["is_error"] is True and invalid["is_error"] is True
    assert "private.test" not in repr(logs)  # the values never reach the logs
    assert await signals_of(rules_service, "invoice") == ["factura", "pago"]
    [proposal] = rules_service.list_proposals()
    assert proposal.add == [Signal.model_validate(sender)]
    assert proposal.proposed_by == "agent:test"
