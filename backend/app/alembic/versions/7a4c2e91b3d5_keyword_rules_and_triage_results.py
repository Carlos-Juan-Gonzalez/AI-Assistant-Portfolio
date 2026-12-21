"""keyword rules and triage results

Creates keyword_rule_groups, keyword_rule_keywords and triage_results, and
seeds the four rules that used to live in code (DEFAULT_KEYWORD_RULES).

The seed is plain data written here on purpose: a migration must not import
application code that keeps changing. `normalized` is normalize_keyword()
of each keyword (lowercase, no accents, single spaces); a migration test
checks it against the function.

Revision ID: 7a4c2e91b3d5
Revises: f3317540909e
Create Date: 2026-12-21 17:45:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '7a4c2e91b3d5'
down_revision: str | Sequence[str] | None = 'f3317540909e'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# label -> [(keyword as typed, normalized)]
SEED_RULES: dict[str, list[tuple[str, str]]] = {
    "invoice": [
        ("factura", "factura"),
        ("invoice", "invoice"),
        ("recibo", "recibo"),
        ("receipt", "receipt"),
        ("pago", "pago"),
        ("payment", "payment"),
        ("cobro", "cobro"),
    ],
    "security": [
        ("contraseña", "contrasena"),
        ("password", "password"),
        ("código de verificación", "codigo de verificacion"),
        ("verification code", "verification code"),
        ("inicio de sesión", "inicio de sesion"),
        ("security alert", "security alert"),
        ("alerta de seguridad", "alerta de seguridad"),
    ],
    "meeting": [
        ("reunión", "reunion"),
        ("meeting", "meeting"),
        ("convocatoria", "convocatoria"),
        ("invitación", "invitacion"),
        ("invitation", "invitation"),
        ("cita", "cita"),
    ],
    "shipping": [
        ("envío", "envio"),
        ("pedido", "pedido"),
        ("shipment", "shipment"),
        ("tracking", "tracking"),
        ("seguimiento", "seguimiento"),
        ("entrega", "entrega"),
        ("delivery", "delivery"),
    ],
}


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    ]


def upgrade() -> None:
    """Upgrade schema."""
    groups = op.create_table('keyword_rule_groups',
    sa.Column('label', sa.String(length=225), nullable=False),
    sa.Column('fields', postgresql.ARRAY(sa.String(length=16)), nullable=False),
    sa.Column('min_matches', sa.Integer(), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    *_timestamps(),
    sa.CheckConstraint('cardinality(fields) >= 1', name=op.f('ck_keyword_rule_groups_fields_not_empty')),
    sa.CheckConstraint('min_matches >= 1', name=op.f('ck_keyword_rule_groups_min_matches_positive')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_keyword_rule_groups'))
    )
    # Unique ignoring case, like Gmail label names (no extension needed).
    op.create_index('uq_keyword_rule_groups_lower_label', 'keyword_rule_groups', [sa.text('lower(label)')], unique=True)

    keywords = op.create_table('keyword_rule_keywords',
    sa.Column('group_id', sa.Integer(), nullable=False),
    sa.Column('keyword', sa.String(length=200), nullable=False),
    sa.Column('normalized_keyword', sa.String(length=200), nullable=False),
    *_timestamps(),
    sa.ForeignKeyConstraint(['group_id'], ['keyword_rule_groups.id'], name=op.f('fk_keyword_rule_keywords_group_id_keyword_rule_groups'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_keyword_rule_keywords')),
    sa.UniqueConstraint('group_id', 'normalized_keyword', name='uq_keyword_rule_keywords_group_id_normalized_keyword')
    )
    op.create_index(op.f('ix_keyword_rule_keywords_group_id'), 'keyword_rule_keywords', ['group_id'], unique=False)

    op.create_table('triage_results',
    sa.Column('batch_id', sa.String(length=32), nullable=False),
    sa.Column('run_id', sa.String(length=32), nullable=True),
    sa.Column('gmail_id', sa.String(length=64), nullable=False),
    sa.Column('thread_id', sa.String(length=64), nullable=True),
    sa.Column('sender', sa.Text(), nullable=True),
    sa.Column('subject', sa.Text(), nullable=True),
    sa.Column('email_date', sa.DateTime(timezone=True), nullable=True),
    sa.Column('source', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('dry_run', sa.Boolean(), nullable=False),
    sa.Column('category', sa.String(length=225), nullable=True),
    sa.Column('rule_group_id', sa.Integer(), nullable=True),
    sa.Column('matched_keywords', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('score', sa.Float(), nullable=True),
    sa.Column('action', sa.String(length=16), nullable=True),
    sa.Column('mark_as_read', sa.Boolean(), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=True),
    sa.Column('reasoning', sa.Text(), nullable=True),
    sa.Column('added_labels', postgresql.ARRAY(sa.String(length=225)), nullable=False),
    sa.Column('removed_labels', postgresql.ARRAY(sa.String(length=225)), nullable=False),
    sa.Column('labels_to_create', postgresql.ARRAY(sa.String(length=225)), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    *_timestamps(),
    sa.CheckConstraint("action IS NULL OR action IN ('keep', 'archive', 'spam', 'trash')", name=op.f('ck_triage_results_action_valid')),
    sa.CheckConstraint("source IN ('keyword', 'agent', 'none')", name=op.f('ck_triage_results_source_valid')),
    sa.CheckConstraint("status IN ('applied', 'dry_run', 'no_match', 'needs_review', 'failed')", name=op.f('ck_triage_results_status_valid')),
    sa.ForeignKeyConstraint(['rule_group_id'], ['keyword_rule_groups.id'], name=op.f('fk_triage_results_rule_group_id_keyword_rule_groups'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_triage_results'))
    )
    op.create_index(op.f('ix_triage_results_batch_id'), 'triage_results', ['batch_id'], unique=False)
    op.create_index(op.f('ix_triage_results_run_id'), 'triage_results', ['run_id'], unique=False)
    op.create_index(op.f('ix_triage_results_status'), 'triage_results', ['status'], unique=False)
    op.create_index('ix_triage_results_created_at', 'triage_results', ['created_at'], unique=False)
    op.create_index('ix_triage_results_gmail_id_dry_run_status', 'triage_results', ['gmail_id', 'dry_run', 'status'], unique=False)

    # --- Seed: the four rules that were in code ---------------------------------------
    op.bulk_insert(groups, [
        {"id": index, "label": label, "fields": ["subject", "body"], "min_matches": 1, "is_active": True}
        for index, label in enumerate(SEED_RULES, start=1)
    ])
    op.bulk_insert(keywords, [
        {"group_id": index, "keyword": keyword, "normalized_keyword": normalized}
        for index, words in enumerate(SEED_RULES.values(), start=1)
        for keyword, normalized in words
    ])
    # Explicit ids were inserted: move the sequences past them.
    op.execute("SELECT setval(pg_get_serial_sequence('keyword_rule_groups', 'id'), (SELECT max(id) FROM keyword_rule_groups))")
    op.execute("SELECT setval(pg_get_serial_sequence('keyword_rule_keywords', 'id'), (SELECT max(id) FROM keyword_rule_keywords))")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_triage_results_gmail_id_dry_run_status', table_name='triage_results')
    op.drop_index('ix_triage_results_created_at', table_name='triage_results')
    op.drop_index(op.f('ix_triage_results_status'), table_name='triage_results')
    op.drop_index(op.f('ix_triage_results_run_id'), table_name='triage_results')
    op.drop_index(op.f('ix_triage_results_batch_id'), table_name='triage_results')
    op.drop_table('triage_results')
    op.drop_index(op.f('ix_keyword_rule_keywords_group_id'), table_name='keyword_rule_keywords')
    op.drop_table('keyword_rule_keywords')
    op.drop_index('uq_keyword_rule_groups_lower_label', table_name='keyword_rule_groups')
    op.drop_table('keyword_rule_groups')
