import pytest

from app.test.integration.conftest import (
    ClientFactory,
    FakeGmailClient,
    text_signals,
    with_settings,
)

DEV = "/dev/triage"
XSS = '<script>alert("x")</script>'


@pytest.mark.parametrize("env", ["production", "staging", "test"])
async def test_dev_page_does_not_exist_outside_development(
    make_client: ClientFactory, env: str
) -> None:
    async with make_client(with_settings(app_env=env)) as client:
        assert (await client.get(DEV)).status_code == 404
        assert (await client.post(f"{DEV}/run", content=b"limit=5")).status_code == 404
        schema = (await client.get("/openapi.json")).json()
    assert not any(path.startswith("/dev") for path in schema["paths"])


async def test_dev_page_lists_escaped_results_and_groups(
    make_client: ClientFactory, gmail: FakeGmailClient
) -> None:
    gmail.add_message("m1", subject=f"Factura {XSS}", sender=f"Evil {XSS} <e@x.test>")
    gmail.add_message("m/2", subject="Hola")
    async with make_client(with_settings(app_env="development")) as client:
        created = await client.post(
            "/api/v1/keyword-rules",
            json={"label": "invoice", "signals": text_signals("factura")},
        )
        assert created.status_code == 201

        run = await client.post(
            f"{DEV}/run",
            content=b"limit=500&query=",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert run.status_code == 303
        location = run.headers["location"]
        assert location.startswith(f"{DEV}?batch_id=") and "processed=2" in location

        page = await client.get(location)
        schema = (await client.get("/openapi.json")).json()

    assert page.status_code == 200
    html = page.text
    assert XSS not in html
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in html
    assert "https://mail.google.com/mail/u/0/#all/m%2F2" in html
    assert "invoice" in html and "factura (subject ×1, strong)" in html
    assert "processed: 2" in html  # summary of the run just launched
    assert gmail.writes == []  # the page only launches dry runs
    assert not any(path.startswith("/dev") for path in schema["paths"])


async def test_dev_page_ignores_invalid_filters(make_client: ClientFactory) -> None:
    async with make_client(with_settings(app_env="development")) as client:
        page = await client.get(DEV, params={"status": "bogus", "dry_run": "maybe"})
    assert page.status_code == 200 and "No results." in page.text
