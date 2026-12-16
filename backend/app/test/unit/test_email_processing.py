import base64
from typing import Any

import pytest

from app.modules.email_processing.classifiers.keyword import KeywordClassifier
from app.modules.email_processing.exceptions import (
    EmailDecodeError,
    KeywordProposalAlreadyResolved,
    KeywordProposalNotFound,
)
from app.modules.email_processing.plain_text import (
    decode_base64,
    extract_body_text,
    html_to_text,
)
from app.modules.email_processing.rules.keyword_rules import KeywordRule
from app.modules.email_processing.rules.store import (
    KeywordProposalStore,
    KeywordRuleStore,
)
from app.modules.email_processing.schemas import (
    EmailContent,
    EmailField,
    KeywordChangeRequest,
    ProposalStatus,
)
from app.modules.email_processing.service import (
    EmailProcessingService,
    KeywordRulesService,
)
from app.modules.email_processing.tools import build_keyword_tools
from app.modules.emails.schemas import EmailCreate, EmailPartCreate


def b64url(text: str, encoding: str = "utf-8") -> str:
    """As Gmail sends it: base64url without padding."""
    return base64.urlsafe_b64encode(text.encode(encoding)).decode().rstrip("=")


# --- plain_text ---------------------------------------------------------------------


def test_decode_base64url_without_padding() -> None:
    assert decode_base64(b64url("¿Reunión mañana? ✔")) == "¿Reunión mañana? ✔"


def test_decode_standard_base64_with_newlines() -> None:
    encoded = base64.b64encode("línea ñ".encode()).decode()
    assert decode_base64(encoded[:4] + "\r\n" + encoded[4:]) == "línea ñ"


def test_decode_falls_back_to_cp1252() -> None:
    assert decode_base64(b64url("Año", encoding="cp1252")) == "Año"


def test_decode_invalid_data_raises() -> None:
    with pytest.raises(EmailDecodeError):
        decode_base64("no es base64!")


def test_html_to_text_formats_blocks() -> None:
    html = """
    <html><head><title>x</title><style>p {color: red}</style></head>
    <body>
      <h1>Hola&nbsp;Carlos</h1>
      <p>Primera línea<br>segunda   línea<br/>tercera</p>
      <p>Tu pedido &amp; factura:</p>
      <ul><li>Uno</li><li>Dos</li></ul>
      <div>Fin</div><script>alert(1)</script>
    </body></html>
    """
    assert html_to_text(html) == (
        "Hola Carlos\n\n"
        "Primera línea\nsegunda línea\ntercera\n\n"
        "Tu pedido & factura:\n\n"
        "- Uno\n- Dos\n"
        "Fin"
    )


def test_html_to_text_removes_invisible_chars_and_extra_blank_lines() -> None:
    html = "<p>Oferta‌͏</p><br><br><br><br><p>Hasta luego</p>"
    assert html_to_text(html) == "Oferta\n\nHasta luego"


def test_extract_body_prefers_plain_over_html() -> None:
    parts = [
        EmailPartCreate(mime_type="text/plain", data=b64url("Texto plano")),
        EmailPartCreate(mime_type="text/html", data=b64url("<p>HTML</p>")),
    ]
    assert extract_body_text(parts) == "Texto plano"


def test_extract_body_falls_back_to_html() -> None:
    parts = [
        EmailPartCreate(mime_type="multipart/alternative", data=None),
        EmailPartCreate(mime_type="text/html", data=b64url("<p>Solo</p><p>HTML</p>")),
    ]
    assert extract_body_text(parts) == "Solo\n\nHTML"


# --- KeywordClassifier --------------------------------------------------------------


async def test_keyword_classifier_ignores_case_and_accents() -> None:
    classifier = KeywordClassifier([KeywordRule(label="meeting", keywords=["reunión"])])
    content = EmailContent(
        gmail_id="1", subject="REUNION semanal", body="Nos vemos en la Reunión"
    )

    [result] = await classifier.classify(content)

    assert result.label == "meeting"
    assert {(m.field, m.count) for m in result.matches} == {
        (EmailField.SUBJECT, 1),
        (EmailField.BODY, 1),
    }


async def test_keyword_classifier_matches_whole_words_and_phrases() -> None:
    classifier = KeywordClassifier(
        [
            KeywordRule(label="invoice", keywords=["pago"]),
            KeywordRule(label="security", keywords=["código de verificación"]),
        ]
    )
    content = EmailContent(
        gmail_id="1", subject="La pagoda", body="Tu codigo de\nverificacion es 1234"
    )

    results = await classifier.classify(content)

    assert [r.label for r in results] == ["security"]


async def test_keyword_classifier_respects_fields_and_min_matches() -> None:
    classifier = KeywordClassifier(
        [
            KeywordRule(
                label="subject-only", keywords=["factura"], fields=[EmailField.SUBJECT]
            ),
            KeywordRule(label="strict", keywords=["factura", "pago"], min_matches=2),
        ]
    )
    content = EmailContent(gmail_id="1", subject="Hola", body="Adjunto la factura")

    assert await classifier.classify(content) == []


# --- Service ------------------------------------------------------------------------


async def test_service_processes_email_create() -> None:
    email = EmailCreate(
        gmail_id="abc",
        thread_id="t",
        subject="Tu factura de diciembre",
        parts=[
            EmailPartCreate(
                mime_type="text/html", data=b64url("<p>Importe del pago: 10&euro;</p>")
            )
        ],
    )
    service = EmailProcessingService(
        [
            KeywordClassifier(
                [KeywordRule(label="invoice", keywords=["factura", "pago"])]
            )
        ]
    )

    result = await service.process(email)

    assert result.content.body == "Importe del pago: 10€"
    assert result.labels == ["invoice"]
    assert result.classifications[0].score == 2.0


# --- EmailCreate.from_gmail: nested parts ------------------------------------------


def gmail_message(payload: dict[str, Any]) -> dict[str, Any]:
    return {"id": "m1", "threadId": "t1", "payload": {"headers": [], **payload}}


def test_from_gmail_flattens_nested_parts() -> None:
    message = gmail_message(
        {
            "mimeType": "multipart/mixed",
            "parts": [
                {
                    "mimeType": "multipart/alternative",
                    "parts": [
                        {"mimeType": "text/plain", "body": {"data": b64url("plano")}},
                        {
                            "mimeType": "text/html",
                            "body": {"data": b64url("<p>html</p>")},
                        },
                    ],
                },
                {"mimeType": "application/pdf", "body": {"attachmentId": "att-1"}},
            ],
        }
    )

    parts = EmailCreate.from_gmail(message).parts

    assert [p.mime_type for p in parts] == [
        "text/plain",
        "text/html",
        "application/pdf",
    ]
    assert extract_body_text(parts) == "plano"


def test_from_gmail_single_part_message() -> None:
    message = gmail_message(
        {"mimeType": "text/html", "body": {"data": b64url("<b>hola</b>")}}
    )

    parts = EmailCreate.from_gmail(message).parts

    assert [p.mime_type for p in parts] == ["text/html"]
    assert extract_body_text(parts) == "hola"


# --- Keyword proposals ----------------------------------------------------------------


@pytest.fixture
def rules_service() -> KeywordRulesService:
    rules = KeywordRuleStore(
        [KeywordRule(label="invoice", keywords=["factura", "pago"])]
    )
    return KeywordRulesService(rules, KeywordProposalStore())


def test_proposal_is_not_applied_until_approved(
    rules_service: KeywordRulesService,
) -> None:
    proposal = rules_service.propose(
        KeywordChangeRequest(
            label="invoice", add=["Recibo", "FACTURA"], remove=["pago"]
        ),
        proposed_by="agent:test",
    )

    assert rules_service.list_rules()[0].keywords == ["factura", "pago"]
    assert rules_service.list_proposals() == [proposal]

    rule = rules_service.approve(proposal.id)

    assert rule is not None and rule.keywords == ["factura", "Recibo"]
    assert rules_service.list_proposals() == []
    assert rules_service.get_proposal(proposal.id).status == ProposalStatus.APPROVED


def test_reject_and_double_resolution(rules_service: KeywordRulesService) -> None:
    proposal = rules_service.propose(
        KeywordChangeRequest(label="invoice", add=["cobro"]), proposed_by="agent:test"
    )
    rules_service.reject(proposal.id)

    assert rules_service.list_rules()[0].keywords == ["factura", "pago"]
    with pytest.raises(KeywordProposalAlreadyResolved):
        rules_service.approve(proposal.id)
    with pytest.raises(KeywordProposalNotFound):
        rules_service.approve("missing")


def test_approve_creates_and_removes_rules(rules_service: KeywordRulesService) -> None:
    new = rules_service.propose(
        KeywordChangeRequest(label="travel", add=["vuelo"]), proposed_by="a"
    )
    empty = rules_service.propose(
        KeywordChangeRequest(label="invoice", remove=["factura", "pago"]),
        proposed_by="a",
    )
    rules_service.approve(new.id)
    assert rules_service.approve(empty.id) is None

    assert [r.label for r in rules_service.list_rules()] == ["travel"]


async def test_classifier_sees_approved_changes(
    rules_service: KeywordRulesService,
) -> None:
    store = KeywordRuleStore([KeywordRule(label="invoice", keywords=["factura"])])
    service = KeywordRulesService(store, KeywordProposalStore())
    classifier = KeywordClassifier(store)
    content = EmailContent(gmail_id="1", subject="Tu recibo")

    assert await classifier.classify(content) == []
    service.approve(
        service.propose(
            KeywordChangeRequest(label="invoice", add=["recibo"]), proposed_by="a"
        ).id
    )
    assert [r.label for r in await classifier.classify(content)] == ["invoice"]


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
    assert rules_service.list_rules()[0].keywords == ["factura", "pago"]
    [proposal] = rules_service.list_proposals()
    assert proposal.add == ["cobro"] and proposal.proposed_by == "agent:test"
