import base64
from typing import Any

import pytest
from pydantic import ValidationError

from app.modules.email_processing.classifiers.keyword import KeywordClassifier
from app.modules.email_processing.exceptions import (
    EmailDecodeError,
    InvalidKeywordGroup,
)
from app.modules.email_processing.normalization import (
    extract_sender_address,
    normalize_keyword,
    sender_matches,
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
from app.modules.email_processing.schemas import (
    EmailContent,
    EmailField,
    Signal,
    SignalStrength,
    SignalType,
)
from app.modules.email_processing.service import EmailProcessingService
from app.modules.emails.schemas import EmailCreate, EmailPartCreate
from app.test.unit.fakes import rule, signal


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


async def labels(content: EmailContent, *rules: KeywordRule) -> list[str]:
    return [r.label for r in await KeywordClassifier(rules).classify(content)]


def weak(value: str, type: str = "text") -> Signal:
    return signal(value, "weak", type)


async def test_text_ignores_case_and_accents_and_says_where_it_matched() -> None:
    content = EmailContent(
        gmail_id="1", subject="REUNION semanal", body="Nos vemos en la Reunión"
    )
    [result] = await KeywordClassifier([rule("meeting", "reunión")]).classify(content)
    assert {(m.field, m.count, m.type, m.strength) for m in result.matches} == {
        (EmailField.SUBJECT, 1, SignalType.TEXT, SignalStrength.STRONG),
        (EmailField.BODY, 1, SignalType.TEXT, SignalStrength.STRONG),
    }


async def test_text_matches_whole_words_and_phrases() -> None:
    content = EmailContent(
        gmail_id="1", subject="La pagoda", body="Tu codigo de\nverificacion es 1234"
    )
    assert await labels(
        content, rule("invoice", "pago"), rule("security", "código de verificación")
    ) == ["security"]


@pytest.mark.parametrize(
    ("subject", "body", "sender", "matches"),
    [
        ("Hola", "alfa", "", False),  # one weak text in the body
        ("Hola", "alfa y otra vez alfa", "", False),  # still one distinct signal
        ("Hola", "alfa y beta", "", True),
        ("Sobre alfa", "", "", True),  # one weak text in the subject
        ("Hola", "", "x@shop.test", False),  # one weak sender
        ("Hola", "alfa", "x@shop.test", True),  # weak sender + weak text
        ("Hola", "gamma", "", True),  # strong text in the body
        ("Hola", "", "news@strong.test", True),  # strong sender
    ],
)
async def test_strong_and_weak_signals(
    subject: str, body: str, sender: str, matches: bool
) -> None:
    group = rule(
        "group",
        weak("alfa"),
        weak("beta"),
        "gamma",
        weak("shop.test", "sender"),
        weak("x@shop.test", "sender"),  # with the domain: one weak signal, not two
        signal("news@strong.test", type="sender"),
    )
    content = EmailContent(gmail_id="1", subject=subject, body=body, sender=sender)
    assert await labels(content, group) == (["group"] if matches else [])


@pytest.mark.parametrize(
    ("value", "address", "matches"),
    [
        ("a@b.com", "a@b.com", True),
        ("a@b.com", "c@b.com", False),
        ("a@b.com", "a@mail.b.com", False),
        ("b.com", "anyone@b.com", True),
        ("B.com", "anyone@mail.b.com", True),
        ("b.com", "anyone@otrob.com", False),
        ("b.com", "anyone@b.com.evil.test", False),
        ("b.com", "", False),
    ],
)
def test_sender_address_and_domain(value: str, address: str, matches: bool) -> None:
    assert sender_matches(address, signal(value, type="sender").normalized) is matches


@pytest.mark.parametrize(
    ("header", "address"),
    [
        ("LinkedIn <Jobs@LinkedIn.com>", "jobs@linkedin.com"),
        ("jobs@linkedin.com", "jobs@linkedin.com"),
        ('"Doe, John" <john@x.test>', "john@x.test"),
        # Fake display names: only the real address counts.
        ("jobs@linkedin.com <x@evil.test>", "x@evil.test"),
        ('"jobs@linkedin.com" <x@evil.test>', "x@evil.test"),
        ('"LinkedIn <jobs@linkedin.com>" <x@evil.test>', "x@evil.test"),
        # Malformed, ambiguous or lookalike: no sender at all.
        ('x@evil.test "<jobs@linkedin.com>"', ""),
        ('x@evil.test "a <jobs@linkedin.com>', ""),
        ("<x@evil.test> <jobs@linkedin.com>", ""),
        ("x@evil.test, LinkedIn <jobs@linkedin.com>", ""),
        ("x@evil.test, jobs@linkedin.com", ""),
        ("jobs@línkedin.com", ""),
        ("jobs@lin\u212aedin.com", ""),  # Kelvin sign: lower() gives "k"
        ("LinkedIn", ""),
        ("", ""),
        (None, ""),
    ],
)
def test_extract_sender_address(header: str | None, address: str) -> None:
    assert extract_sender_address(header) == address


async def test_priority_wins_over_the_number_of_matches() -> None:
    content = EmailContent(gmail_id="1", subject="uno dos tres")
    many = rule("many", "dos", "tres", id=1, priority=20)
    first = rule("first", "uno", id=9, priority=10)
    assert await labels(content, many, first) == ["first", "many"]


async def test_priority_ties_are_resolved_by_id() -> None:
    content = EmailContent(gmail_id="1", subject="uno")
    a, b = rule("a", "uno", id=2), rule("b", "uno", id=1)
    assert await labels(content, a, b) == await labels(content, b, a) == ["b", "a"]


@pytest.mark.parametrize(
    ("type", "value"),
    [
        ("text", "  "),
        ("text", "\u0301"),  # only an accent: nothing left to match
        ("sender", "Nombre <a@b.com>"),
        ("sender", "b"),
        ("sender", "@b.com"),
        ("sender", "línkedin.com"),
    ],
)
def test_invalid_signals_are_rejected(type: str, value: str) -> None:
    with pytest.raises(ValidationError):
        signal(value, type=type)


# --- Service ------------------------------------------------------------------------


async def test_service_processes_email_create() -> None:
    email = EmailCreate(
        gmail_id="abc",
        thread_id="t",
        sender="Tienda <Hola@Tienda.test>",
        subject="Tu factura de diciembre",
        parts=[
            EmailPartCreate(
                mime_type="text/html", data=b64url("<p>Importe del pago: 10&euro;</p>")
            )
        ],
    )
    service = EmailProcessingService(
        [KeywordClassifier([rule("invoice", "factura", "pago")])]
    )

    result = await service.process(email)

    assert result.content.body == "Importe del pago: 10€"
    assert result.content.sender == "hola@tienda.test"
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
        assert await labels(content, rule("security", keyword)) == ["security"]


async def test_classifier_works_on_an_immutable_snapshot() -> None:
    rules = [rule("invoice", "factura", id=7)]
    classifier = KeywordClassifier(rules)
    rules.append(rule("meeting", "reunión"))

    content = EmailContent(gmail_id="1", subject="Factura y reunión")
    results = await classifier.classify(content)
    assert [r.label for r in results] == ["invoice"]
    assert results[0].rule_id == 7
    with pytest.raises(ValidationError):  # frozen
        rules[0].signals = ()  # type: ignore[misc]


@pytest.mark.parametrize(
    ("is_active", "signals", "ok"),
    [
        (False, [], True),  # empty groups may exist, inactive
        (True, [], False),  # ... never active
        (True, [signal("b.com", "weak", "sender")], False),
        # Several weak senders still count as one weak signal.
        (True, [signal(d, "weak", "sender") for d in ("b.com", "c.com")], False),
        (False, [signal("b.com", "weak", "sender")], True),
        (True, [signal("b.com", "strong", "sender")], True),
        (True, [signal("alfa", "weak")], True),  # matches in a subject
    ],
)
def test_group_invariants(is_active: bool, signals: list[Signal], ok: bool) -> None:
    if ok:
        check_group_state(is_active=is_active, signals=signals)
    else:
        with pytest.raises(InvalidKeywordGroup):
            check_group_state(is_active=is_active, signals=signals)
