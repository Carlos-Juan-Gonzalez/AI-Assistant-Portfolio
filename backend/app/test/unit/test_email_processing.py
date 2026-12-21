import base64
from typing import Any

import pytest
from pydantic import ValidationError

from app.modules.email_processing.classifiers.keyword import (
    KeywordClassifier,
    normalize_keyword,
)
from app.modules.email_processing.exceptions import (
    EmailDecodeError,
    InvalidKeywordGroup,
)
from app.modules.email_processing.plain_text import (
    decode_base64,
    extract_body_text,
    html_to_text,
)
from app.modules.email_processing.rules.keyword_rules import (
    KeywordRule,
    check_group_state,
)
from app.modules.email_processing.schemas import EmailContent, EmailField
from app.modules.email_processing.service import EmailProcessingService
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


# --- Normalization, snapshots and group invariants -----------------------------------


@pytest.mark.parametrize(
    ("typed", "normalized"),
    [
        ("Reunión", "reunion"),
        ("  Código   de\tVerificación ", "codigo de verificacion"),
        ("ENVÍO", "envio"),
    ],
)
def test_normalize_keyword(typed: str, normalized: str) -> None:
    assert normalize_keyword(typed) == normalized


async def test_keywords_with_same_normalized_form_match_the_same() -> None:
    content = EmailContent(gmail_id="1", subject="Tu codigo  de verificacion")
    for keyword in ["Código de verificación", "codigo   DE verificacion"]:
        classifier = KeywordClassifier(
            [KeywordRule(label="security", keywords=[keyword])]
        )
        assert [r.label for r in await classifier.classify(content)] == ["security"]


async def test_classifier_works_on_an_immutable_snapshot() -> None:
    rules = [KeywordRule(id=7, label="invoice", keywords=["factura"])]
    classifier = KeywordClassifier(rules)
    rules.append(KeywordRule(label="meeting", keywords=["reunión"]))

    content = EmailContent(gmail_id="1", subject="Factura y reunión")
    results = await classifier.classify(content)
    assert [r.label for r in results] == ["invoice"]
    assert results[0].rule_id == 7
    with pytest.raises(ValidationError):  # frozen
        rules[0].keywords = ("otra",)  # type: ignore[misc]


@pytest.mark.parametrize(
    ("is_active", "count", "min_matches", "ok"),
    [
        (False, 0, 1, True),  # empty groups may exist, inactive
        (True, 0, 1, False),  # ... never active
        (True, 1, 2, False),  # an active group must be able to match
        (True, 2, 2, True),
        (False, 1, 3, True),
    ],
)
def test_group_invariants(
    is_active: bool, count: int, min_matches: int, ok: bool
) -> None:
    def check() -> None:
        check_group_state(
            is_active=is_active, keyword_count=count, min_matches=min_matches
        )

    if ok:
        check()
    else:
        with pytest.raises(InvalidKeywordGroup):
            check()
