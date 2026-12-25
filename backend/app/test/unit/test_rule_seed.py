"""The rules loaded by the migration, on the kind of emails they are for.

Only invented texts and service senders: this repository is public.
"""

import importlib.util
from pathlib import Path

import pytest

from app.modules.email_processing.classifiers.keyword import KeywordClassifier
from app.modules.email_processing.normalization import normalize_keyword
from app.modules.email_processing.rules.keyword_rules import (
    KeywordRule,
    check_group_state,
)
from app.modules.email_processing.schemas import EmailContent, SignalType
from app.test.unit.fakes import rule, signal

VERSIONS = Path(__file__).parents[2] / "alembic" / "versions"


def seed_rules() -> list[KeywordRule]:
    path = VERSIONS / "c5d81f0a6b27_rule_signals.py"
    spec = importlib.util.spec_from_file_location("rule_signals", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return [
        rule(
            label,
            *(
                signal(value, strength, kind)
                for (kind, strength), values in by_kind.items()
                for value in values
            ),
            id=position,
            priority=position * 10,
        )
        for position, (label, by_kind) in enumerate(module.SEED_GROUPS, start=1)
    ]


SEED = seed_rules()


async def winner(subject: str, body: str = "", sender: str = "") -> str | None:
    content = EmailContent(gmail_id="1", subject=subject, body=body, sender=sender)
    results = await KeywordClassifier(SEED).classify(content)
    return results[0].label if results else None


def test_seed_groups_are_valid() -> None:
    assert [group.label for group in SEED] == [
        "Seguridad",
        "Trabajo/Procesos",
        "Trabajo/Ofertas",
        "Facturas",
        "Compras",
        "Citas",
        "Desarrollo",
    ]
    loose = ["pago", "cita", "oferta", "seguimiento", "invitación", "position"]
    forbidden = {normalize_keyword(word) for word in loose}
    for group in SEED:
        check_group_state(is_active=True, signals=group.signals)
        assert len({s.key for s in group.signals}) == len(group.signals)
        assert not forbidden & {s.normalized for s in group.signals}
    senders = {
        s.normalized for g in SEED for s in g.signals if s.type == SignalType.SENDER
    }
    assert "linkedin.com" not in senders


@pytest.mark.parametrize(
    ("subject", "body", "expected"),
    [
        ("Tu código de verificación es 123456", "", "Seguridad"),
        ("Security alert", "", "Seguridad"),
        # Applications: received, next round and rejections.
        ("Gracias", "Hemos recibido tu candidatura.", "Trabajo/Procesos"),
        ("Novedades", "Pasamos a la siguiente ronda.", "Trabajo/Procesos"),
        (
            "Novedades",
            "Nos gustaría que pasaras a la siguiente ronda de entrevistas.",
            "Trabajo/Procesos",
        ),
        (
            "Hello",
            "We would like to invite you to the next round of interviews.",
            "Trabajo/Procesos",
        ),
        ("Hola", "Lamentamos no seguir con el proceso.", "Trabajo/Procesos"),
        (
            "Hola",
            "Vamos a continuar con perfiles que se ajustan más a lo que buscamos.",
            "Trabajo/Procesos",
        ),
        (
            "Hola",
            "Hemos decidido no seguir adelante con tu candidatura.",
            "Trabajo/Procesos",
        ),
        (
            "Hello",
            "We have decided to move forward with other candidates.",
            "Trabajo/Procesos",
        ),
        (
            "Hello",
            "Unfortunately, we will not be moving forward with your application.",
            "Trabajo/Procesos",
        ),
        ("Alerta de empleo", "", "Trabajo/Ofertas"),
        ("Your job alert for backend", "", "Trabajo/Ofertas"),
        # Invoices, subscriptions and renewals.
        ("Tu factura de diciembre", "", "Facturas"),
        ("Aviso", "Tu suscripción se renovará el 3 de enero.", "Facturas"),
        ("Aviso de renovación", "", "Facturas"),
        ("Hello", "Your subscription has been renewed.", "Facturas"),
        ("Your free trial ends tomorrow", "", "Facturas"),
        ("Tu pedido ha sido enviado", "", "Compras"),
        ("Invitación: Demo", "", "Citas"),
        ("[repo] Run failed: CI", "", "Desarrollo"),
        # Newsletter footers and loose words match nothing.
        ("Novedades", "Gestiona o cancela tu suscripción aquí.", None),
        ("News", "Manage your subscription or unsubscribe.", None),
        ("La oferta de la semana", "Pago en tres plazos y cita previa", None),
        ("Verify your email address", "", None),
    ],
)
async def test_seed_classification(
    subject: str, body: str, expected: str | None
) -> None:
    assert await winner(subject, body) == expected


async def test_linkedin_is_an_offer_only_from_the_alerts_address() -> None:
    subject, body = "Mira esta publicación", "We are hiring: see the position"
    assert await winner(subject, body, "messages-noreply@linkedin.com") is None
    assert (
        await winner(subject, body, "jobalerts-noreply@linkedin.com")
        == "Trabajo/Ofertas"
    )


async def test_priority_between_seed_groups() -> None:
    # The invoice of an order, and a verification code in a pull request.
    assert (
        await winner("Tu factura disponible", "Tu pedido ha sido enviado") == "Facturas"
    )
    assert await winner("Pull request", "Tu código de verificación es 1") == "Seguridad"
