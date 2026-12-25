"""rule signals: new rule model and rules rebuilt from scratch

Groups get a priority and a list of signals (sender or text, strong or weak)
instead of keywords, fields and min_matches.

DELETES EVERY keyword rule group and keyword (the four seeded by 7a4c2e91b3d5
and any created through the API) and loads the seven groups below.
triage_results is kept as it is: its foreign key to the groups is dropped so
that rule_group_id stays as a historical id. The id sequence is not reset, so
the new groups never reuse an old id.

The downgrade restores the previous schema with NO rules: the deleted ones
cannot be recovered and the ones loaded here are deleted. It keeps the
history except the rule_group_id links, which the old foreign key does not
allow. Results matched by sender cannot be read by the old code.

The seed is plain data and `_normalize` a frozen copy, on purpose: a migration
must not import application code that keeps changing. A migration test checks
them against the application. This repository is public: only senders of
services here, never of people.

Revision ID: c5d81f0a6b27
Revises: 7a4c2e91b3d5
Create Date: 2026-12-25 12:00:00.000000

"""
import unicodedata
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'c5d81f0a6b27'
down_revision: str | Sequence[str] | None = '7a4c2e91b3d5'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (label, {(type, strength): values}) in priority order.
SEED_GROUPS: list[tuple[str, dict[tuple[str, str], list[str]]]] = [
    ("Seguridad", {
        ("text", "strong"): [
            "tu código de verificación",
            "tu código de acceso",
            "tu código de seguridad",
            "código de un solo uso",
            "nuevo inicio de sesión",
            "has solicitado restablecer tu contraseña",
            "tu contraseña se ha cambiado",
            "tu contraseña ha sido cambiada",
            "your verification code",
            "your security code",
            "your login code",
            "one-time code",
            "new sign-in to",
            "new login to",
            "requested a password reset",
            "your password has been changed",
            "your password was changed",
            "oauth application has been added to your account",
        ],
        ("text", "weak"): [
            "código de verificación",
            "restablecer tu contraseña",
            "restablece tu contraseña",
            "alerta de seguridad",
            "verificación en dos pasos",
            "verification code",
            "reset your password",
            "security alert",
            "two-factor authentication",
        ],
    }),
    ("Trabajo/Procesos", {
        ("sender", "strong"): ["candidates.workablemail.com"],
        ("text", "strong"): [
            # Received, interviews
            "hemos recibido tu candidatura",
            "hemos recibido su candidatura",
            "gracias por tu candidatura",
            "gracias por su candidatura",
            "gracias por postularte",
            "tu candidatura ha sido",
            "su candidatura ha sido",
            "nos gustaría entrevistarte",
            "thank you for applying to",
            "thanks for applying to",
            "your application was sent to",
            "your job application",
            "like to schedule an interview",
            "invite you to interview",
            "invite you to an interview",
            # Next round
            "pasas a la siguiente fase",
            "has pasado a la siguiente fase",
            "pasamos a la siguiente ronda",
            "siguiente ronda de entrevistas",
            "próxima ronda de entrevistas",
            "siguiente fase del proceso de selección",
            "avanzar en el proceso de selección",
            "continuar en el proceso de selección",
            "actualización de tu candidatura",
            "actualización sobre tu candidatura",
            "next round of interviews",
            "next stage of the interview process",
            "next stage of the hiring process",
            "next stage of the recruitment process",
            "next stage of the selection process",
            "next step in the interview process",
            "next step in the hiring process",
            # Rejections
            "tu candidatura no ha sido",
            "su candidatura no ha sido",
            "descartado tu candidatura",
            "no continuar con tu candidatura",
            "no seguir con tu candidatura",
            "no seguir adelante con tu candidatura",
            "no avanzar con tu candidatura",
            "no continuar con el proceso",
            "no seguir con el proceso",
            "no seguir adelante con el proceso",
            "continuar con otros candidatos",
            "continuar con otras candidaturas",
            "continuar con otros perfiles",
            "avanzar con otros candidatos",
            "avanzar con otros perfiles",
            "seguir adelante con otros candidatos",
            "seguir adelante con otros perfiles",
            "continuar con perfiles que",
            "perfiles que se ajustan más",
            "perfiles que se ajustan mejor",
            "perfiles que se ajusten más",
            "perfiles que encajan mejor",
            "perfil se ajusta más",
            "perfil se ajusta mejor",
            "candidatos que se ajustan más",
            "candidatos que se ajustan mejor",
            "not to move forward with your application",
            "not be moving forward with your application",
            "not to proceed with your application",
            "not be proceeding with your application",
            "move forward with other candidates",
            "moving forward with other candidates",
            "proceed with other candidates",
            "pursue other candidates",
            "candidates whose experience more closely",
            "candidates whose qualifications more closely",
            "unable to offer you the position",
        ],
        ("text", "weak"): [
            "estado de tu candidatura",
            "tu candidatura para",
            "proceso de selección",
            "pasar a la siguiente fase",
            "pasar a la siguiente ronda",
            "no has sido seleccionado",
            "no has sido seleccionada",
            "your application to",
            "update on your application",
            "schedule an interview",
            "interview invitation",
            "selection process",
            "to the next round",
            "to the next stage",
            "not been selected",
        ],
    }),
    ("Trabajo/Ofertas", {
        ("sender", "strong"): [
            "jobalerts-noreply@linkedin.com",
            "ofertas@push.infojobs.net",
        ],
        ("sender", "weak"): [
            "system@info.jobtoday.com",
            "jobs2web.com",
        ],
        ("text", "strong"): [
            "nuevas ofertas de empleo",
            "empleos recomendados para ti",
            "ofertas de empleo para ti",
            "nuevos empleos para ti",
            "new jobs for you",
            "recommended jobs for you",
            "jobs recommended for you",
            "new jobs posted from",
        ],
        ("text", "weak"): [
            "alerta de empleo",
            "empleos recomendados",
            "ofertas de empleo",
            "ofertas de trabajo",
            "job alert",
            "jobs you may be interested in",
        ],
    }),
    ("Facturas", {
        ("text", "strong"): [
            # Invoices and receipts
            "factura disponible",
            "tu factura ya está disponible",
            "adjuntamos tu factura",
            "hemos recibido tu pago",
            "payment receipt",
            "your invoice is available",
            "your receipt from",
            "we received your payment",
            # Subscriptions and renewals
            "tu suscripción se ha renovado",
            "tu suscripción ha sido renovada",
            "hemos renovado tu suscripción",
            "tu suscripción se renovará",
            "tu suscripción se renueva",
            "renovación de tu suscripción",
            "renovación automática de tu suscripción",
            "tu suscripción caduca",
            "tu suscripción ha caducado",
            "tu suscripción está a punto de caducar",
            "tu plan se renovará",
            "tu membresía se renovará",
            "tu prueba gratuita termina",
            "tu periodo de prueba termina",
            "renovación de tu dominio",
            "renovación de tu póliza",
            "renovación de tu seguro",
            "your subscription has been renewed",
            "your subscription was renewed",
            "your subscription will renew",
            "your subscription will be renewed",
            "your subscription will automatically renew",
            "your subscription renews",
            "your subscription expires",
            "your subscription has expired",
            "your subscription is about to expire",
            "your membership will renew",
            "your membership has been renewed",
            "your free trial ends",
            "your free trial is ending",
            "your trial ends",
            "your trial is ending",
        ],
        ("text", "weak"): [
            "tu factura",
            "recibo de pago",
            "confirmación de pago",
            "your invoice",
            "your receipt",
            "payment confirmation",
            "renovación de suscripción",
            "aviso de renovación",
            "recordatorio de renovación",
            "próxima renovación",
            "se renovará automáticamente",
            "subscription renewal",
            "renewal notice",
            "renewal reminder",
            "upcoming renewal",
            "will renew automatically",
        ],
    }),
    ("Compras", {
        ("text", "strong"): [
            "tu pedido ha sido enviado",
            "hemos recibido tu pedido",
            "tu pedido está en camino",
            "tu paquete está en camino",
            "tu pedido ha sido entregado",
            "your order has shipped",
            "your order has been shipped",
            "your package is on the way",
            "your package was delivered",
            "out for delivery",
        ],
        ("text", "weak"): [
            "confirmación de pedido",
            "número de pedido",
            "número de seguimiento",
            "order confirmation",
            "order number",
            "tracking number",
        ],
    }),
    ("Citas", {
        ("text", "strong"): [
            "confirmación de cita",
            "tu cita ha sido confirmada",
            "recordatorio de cita",
            "recordatorio de tu cita",
            "te ha invitado a una reunión",
            "your appointment is confirmed",
            "appointment confirmation",
            "appointment reminder",
            "invited you to a meeting",
        ],
        ("text", "weak"): [
            "cita confirmada",
            "invitación:",
            "invitación actualizada:",
            "evento cancelado:",
            "meeting invitation",
            "invitation:",
            "updated invitation:",
            "canceled event:",
        ],
    }),
    ("Desarrollo", {
        ("sender", "weak"): ["github.com"],
        ("text", "strong"): [
            "ha fallado el despliegue",
            "requested your review on",
            "all jobs have failed",
            "some jobs were not successful",
        ],
        ("text", "weak"): [
            "despliegue fallido",
            "error de compilación",
            "pull request",
            "workflow run",
            "run failed",
            "build failed",
            "deployment failed",
            "google cloud",
        ],
    }),
]

FK_RESULTS_GROUP = 'fk_triage_results_rule_group_id_keyword_rule_groups'


def _normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).split())


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    ]


def upgrade() -> None:
    """Upgrade schema and replace the rules."""
    # Before deleting the groups: ON DELETE SET NULL would change the history.
    op.drop_constraint(op.f(FK_RESULTS_GROUP), 'triage_results', type_='foreignkey')
    op.drop_index(op.f('ix_keyword_rule_keywords_group_id'), table_name='keyword_rule_keywords')
    op.drop_table('keyword_rule_keywords')
    op.execute("DELETE FROM keyword_rule_groups")

    op.drop_constraint(op.f('ck_keyword_rule_groups_fields_not_empty'), 'keyword_rule_groups', type_='check')
    op.drop_constraint(op.f('ck_keyword_rule_groups_min_matches_positive'), 'keyword_rule_groups', type_='check')
    op.drop_column('keyword_rule_groups', 'fields')
    op.drop_column('keyword_rule_groups', 'min_matches')
    op.add_column('keyword_rule_groups', sa.Column('priority', sa.Integer(), nullable=False))
    op.create_check_constraint(op.f('ck_keyword_rule_groups_priority_positive'), 'keyword_rule_groups', 'priority >= 1')

    signals = op.create_table('keyword_rule_signals',
    sa.Column('group_id', sa.Integer(), nullable=False),
    sa.Column('type', sa.String(length=16), nullable=False),
    sa.Column('strength', sa.String(length=16), nullable=False),
    sa.Column('value', sa.String(length=254), nullable=False),
    sa.Column('normalized_value', sa.String(length=254), nullable=False),
    *_timestamps(),
    sa.CheckConstraint("type IN ('sender', 'text')", name=op.f('ck_keyword_rule_signals_type_valid')),
    sa.CheckConstraint("strength IN ('strong', 'weak')", name=op.f('ck_keyword_rule_signals_strength_valid')),
    sa.ForeignKeyConstraint(['group_id'], ['keyword_rule_groups.id'], name=op.f('fk_keyword_rule_signals_group_id_keyword_rule_groups'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_keyword_rule_signals')),
    sa.UniqueConstraint('group_id', 'type', 'normalized_value', name='uq_keyword_rule_signals_group_id_type_normalized_value')
    )
    op.create_index(op.f('ix_keyword_rule_signals_group_id'), 'keyword_rule_signals', ['group_id'], unique=False)

    # --- Seed: priorities 10, 20, 30... leave room to insert groups -------------------
    groups = sa.table('keyword_rule_groups', sa.column('id'), sa.column('label'), sa.column('priority'))
    for position, (label, by_kind) in enumerate(SEED_GROUPS, start=1):
        op.execute(groups.insert().values(label=label, priority=position * 10))
        group_id = sa.select(groups.c.id).where(groups.c.label == label).scalar_subquery()
        for (kind, strength), values in by_kind.items():
            for value in values:
                op.execute(signals.insert().values(
                    group_id=group_id, type=kind, strength=strength,
                    value=value, normalized_value=_normalize(value),
                ))


def downgrade() -> None:
    """Previous schema, without rules: the ones deleted by the upgrade are lost."""
    op.drop_index(op.f('ix_keyword_rule_signals_group_id'), table_name='keyword_rule_signals')
    op.drop_table('keyword_rule_signals')
    op.execute("DELETE FROM keyword_rule_groups")
    op.drop_constraint(op.f('ck_keyword_rule_groups_priority_positive'), 'keyword_rule_groups', type_='check')
    op.drop_column('keyword_rule_groups', 'priority')
    op.add_column('keyword_rule_groups', sa.Column('fields', postgresql.ARRAY(sa.String(length=16)), nullable=False))
    op.add_column('keyword_rule_groups', sa.Column('min_matches', sa.Integer(), nullable=False))
    op.create_check_constraint(op.f('ck_keyword_rule_groups_fields_not_empty'), 'keyword_rule_groups', 'cardinality(fields) >= 1')
    op.create_check_constraint(op.f('ck_keyword_rule_groups_min_matches_positive'), 'keyword_rule_groups', 'min_matches >= 1')

    op.create_table('keyword_rule_keywords',
    sa.Column('group_id', sa.Integer(), nullable=False),
    sa.Column('keyword', sa.String(length=200), nullable=False),
    sa.Column('normalized_keyword', sa.String(length=200), nullable=False),
    *_timestamps(),
    sa.ForeignKeyConstraint(['group_id'], ['keyword_rule_groups.id'], name=op.f('fk_keyword_rule_keywords_group_id_keyword_rule_groups'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_keyword_rule_keywords')),
    sa.UniqueConstraint('group_id', 'normalized_keyword', name='uq_keyword_rule_keywords_group_id_normalized_keyword')
    )
    op.create_index(op.f('ix_keyword_rule_keywords_group_id'), 'keyword_rule_keywords', ['group_id'], unique=False)

    op.execute("UPDATE triage_results SET rule_group_id = NULL WHERE rule_group_id IS NOT NULL")
    op.create_foreign_key(op.f(FK_RESULTS_GROUP), 'triage_results', 'keyword_rule_groups', ['rule_group_id'], ['id'], ondelete='SET NULL')
