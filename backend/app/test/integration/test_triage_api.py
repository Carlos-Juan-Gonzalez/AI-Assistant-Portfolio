from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.main import app
from app.modules.email_processing.models import TriageResult
from app.modules.email_processing.repository import TriageResultRepository
from app.test.integration.conftest import (
    ClientFactory,
    FakeGmailClient,
    text_signals,
    with_settings,
)

RULES = "/api/v1/keyword-rules"
RUN = "/api/v1/triage/run"
RESULTS = "/api/v1/triage/results"


async def seed(client: AsyncClient, gmail: FakeGmailClient) -> None:
    response = await client.post(
        RULES, json={"label": "invoice", "signals": text_signals("factura")}
    )
    assert response.status_code == 201, response.text
    gmail.add_message("m1", subject="Tu factura de diciembre")
    gmail.add_message("m2", subject="Hola", body="¿quedamos?")
    gmail.add_message("m3", subject="Otra", labels=["SPAM"])  # not in INBOX


async def test_default_run_is_dry_and_only_reads_gmail(
    client: AsyncClient, gmail: FakeGmailClient
) -> None:
    await seed(client, gmail)

    response = await client.post(RUN, json={})

    assert response.status_code == 200, response.text
    report = response.json()
    assert report["dry_run"] is True and report["dry_run_forced"] is False
    assert report["summary"] == {
        "examined": 2,
        "processed": 2,
        "skipped": 0,
        "matched": 1,
        "no_match": 1,
        "failed": 0,
    }
    first, second = report["results"]
    assert first["status"] == "dry_run" and first["category"] == "invoice"
    assert first["added_labels"] == ["invoice"] and first["labels_to_create"] == [
        "invoice"
    ]
    assert first["matched_keywords"] == [
        {
            "keyword": "factura",
            "field": "subject",
            "count": 1,
            "type": "text",
            "strength": "strong",
        }
    ]
    assert first["rule_group_id"] is not None and first["run_id"] is None
    assert first["sender"] == "Sender <sender@example.com>"
    assert second["status"] == "needs_review" and second["source"] == "none"
    assert second["added_labels"] == ["Assistant/Review"]
    assert first["removed_labels"] == second["removed_labels"] == ["INBOX"]
    assert gmail.writes == []


async def test_real_run_requested_but_forbidden_by_the_setting(
    make_client: ClientFactory, gmail: FakeGmailClient
) -> None:
    async with make_client(
        with_settings(email_triage_apply_keyword_actions=False), application=app
    ) as client:
        await seed(client, gmail)
        report = (await client.post(RUN, json={"dry_run": False})).json()

    assert report["dry_run"] is True and report["dry_run_forced"] is True
    assert report["requested_dry_run"] is False
    assert {r["dry_run"] for r in report["results"]} == {True}
    assert gmail.writes == []


async def test_real_run_applies_and_later_runs_skip_applied_emails(
    make_client: ClientFactory, gmail: FakeGmailClient
) -> None:
    async with make_client(
        with_settings(email_triage_apply_keyword_actions=True), application=app
    ) as client:
        await seed(client, gmail)
        report = (await client.post(RUN, json={"dry_run": False})).json()
        assert report["dry_run"] is False
        assert [r["status"] for r in report["results"]] == ["applied", "needs_review"]
        assert [name for name, _ in gmail.writes].count("modify_labels") == 2
        for id in ("m1", "m2"):
            assert "INBOX" not in gmail.messages[id]["labelIds"]
            gmail.messages[id]["labelIds"].append("INBOX")  # moved back by hand

        again = (await client.post(RUN, json={"dry_run": False})).json()
        assert again["skipped_gmail_ids"] == ["m1", "m2"]
        assert again["summary"]["processed"] == 0 and again["summary"]["examined"] == 2

        reprocessed = (
            await client.post(RUN, json={"dry_run": True, "reprocess": True})
        ).json()
        assert reprocessed["summary"]["skipped"] == 0


async def test_run_validates_the_limit(client: AsyncClient) -> None:
    assert (await client.post(RUN, json={"limit": 0})).status_code == 422
    assert (await client.post(RUN, json={"limit": 101})).status_code == 422


async def test_results_filters_pagination_and_detail(
    client: AsyncClient, gmail: FakeGmailClient
) -> None:
    await seed(client, gmail)
    first = (await client.post(RUN, json={})).json()
    await client.post(RUN, json={})

    page = (await client.get(RESULTS, params={"limit": 3})).json()
    assert page["total"] == 4 and len(page["items"]) == 3 and page["offset"] == 0
    assert page["items"][0]["id"] > page["items"][1]["id"]  # newest first

    by_status = (await client.get(RESULTS, params={"status": "needs_review"})).json()
    assert {r["gmail_id"] for r in by_status["items"]} == {"m2"}
    by_group = (await client.get(RESULTS, params={"category": "INVOICE"})).json()
    assert by_group["total"] == 2
    by_source = (await client.get(RESULTS, params={"source": "keyword"})).json()
    assert by_source["total"] == 2
    by_batch = (
        await client.get(RESULTS, params={"batch_id": first["batch_id"]})
    ).json()
    assert by_batch["total"] == 2
    real_only = (await client.get(RESULTS, params={"dry_run": "false"})).json()
    assert real_only["total"] == 0
    future = (
        await client.get(RESULTS, params={"date_from": "2999-01-01T00:00:00Z"})
    ).json()
    assert future["total"] == 0
    assert (await client.get(RESULTS, params={"status": "bogus"})).status_code == 422

    result_id = first["results"][0]["id"]
    detail = await client.get(f"{RESULTS}/{result_id}")
    assert detail.status_code == 200 and detail.json()["gmail_id"] == "m1"
    assert (await client.get(f"{RESULTS}/999999")).status_code == 404


async def test_applied_ids_ignore_dry_runs_and_no_match(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = TriageResultRepository(session_factory)

    def row(gmail_id: str, status: str, dry_run: bool) -> TriageResult:
        return TriageResult(
            batch_id="b",
            gmail_id=gmail_id,
            source="keyword",
            status=status,
            dry_run=dry_run,
            matched_keywords=[],
            added_labels=[],
            removed_labels=[],
            labels_to_create=[],
            mark_as_read=False,
        )

    await repository.create(row("a", "applied", False))
    await repository.create(row("b", "dry_run", True))
    await repository.create(row("c", "no_match", False))
    await repository.create(row("d", "needs_review", False))
    await repository.create(row("e", "failed", False))

    assert await repository.applied_gmail_ids(["a", "b", "c", "d", "e", "x"]) == {
        "a",
        "d",
    }


async def test_result_keeps_the_id_of_a_deleted_group_and_old_matches(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    saved = await TriageResultRepository(session_factory).create(
        TriageResult(
            batch_id="b",
            gmail_id="m1",
            source="keyword",
            status="dry_run",
            dry_run=True,
            rule_group_id=424242,
            category="gone",
            # As stored before signals had type and strength.
            matched_keywords=[{"keyword": "x", "field": "body", "count": 2}],
            added_labels=[],
            removed_labels=[],
            labels_to_create=[],
            mark_as_read=False,
        )
    )
    read = (await client.get(f"{RESULTS}/{saved.id}")).json()
    assert read["rule_group_id"] == 424242 and read["category"] == "gone"
    assert read["matched_keywords"] == [
        {"keyword": "x", "field": "body", "count": 2, "type": None, "strength": None}
    ]
