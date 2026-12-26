"""agent triage

What connecting the classification agent needs:

- triage_results: status `quarantined`, sources `guardrail` and `user`, and
  guardrail_signals (empty in the existing rows).
- triage_decisions: questions the agent leaves for the user, and their answers.
- worker_state: reason, cause and date of the last failure.

The downgrade drops the decisions, and turns the results into the closest old
values: `quarantined` into `needs_review`, `guardrail` into `none` and `user`
into `agent`.

Revision ID: b8f3a6d20e74
Revises: e2b94d70c518
Create Date: 2026-12-26 12:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'b8f3a6d20e74'
down_revision: str | Sequence[str] | None = 'e2b94d70c518'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ACTIONS = "('keep', 'archive', 'spam', 'trash')"


def _replace_checks(statuses: str, sources: str) -> None:
    for column, values in (("status", statuses), ("source", sources)):
        name = op.f(f"ck_triage_results_{column}_valid")
        op.drop_constraint(name, "triage_results", type_="check")
        op.create_check_constraint(name, "triage_results", f"{column} IN ({values})")


def upgrade() -> None:
    """Upgrade schema."""
    _replace_checks(
        "'applied', 'dry_run', 'no_match', 'needs_review', 'quarantined', 'failed'",
        "'keyword', 'agent', 'guardrail', 'user', 'none'",
    )
    op.add_column('triage_results', sa.Column('guardrail_signals', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False))

    op.create_table('triage_decisions',
    sa.Column('result_id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.String(length=32), nullable=True),
    sa.Column('dry_run', sa.Boolean(), nullable=False),
    sa.Column('gmail_id', sa.String(length=64), nullable=False),
    sa.Column('thread_id', sa.String(length=64), nullable=True),
    sa.Column('sender', sa.Text(), nullable=True),
    sa.Column('subject', sa.Text(), nullable=True),
    sa.Column('email_date', sa.DateTime(timezone=True), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('reason', sa.String(length=32), nullable=False),
    sa.Column('question', sa.Text(), nullable=False),
    sa.Column('suggestions', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=True),
    sa.Column('reasoning', sa.Text(), nullable=True),
    sa.Column('category', sa.String(length=225), nullable=True),
    sa.Column('action', sa.String(length=16), nullable=True),
    sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('resolution_category', sa.String(length=225), nullable=True),
    sa.Column('resolution_action', sa.String(length=16), nullable=True),
    sa.Column('resolution_mark_as_read', sa.Boolean(), nullable=True),
    sa.Column('resolution_dry_run', sa.Boolean(), nullable=True),
    sa.Column('resolution_result_id', sa.Integer(), nullable=True),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('pending', 'resolved', 'superseded')", name=op.f('ck_triage_decisions_status_valid')),
    sa.CheckConstraint("reason IN ('uncertain', 'low_confidence', 'unknown_category', 'manipulation_suspected', 'approval_required')", name=op.f('ck_triage_decisions_reason_valid')),
    sa.CheckConstraint(f"action IS NULL OR action IN {_ACTIONS}", name=op.f('ck_triage_decisions_action_valid')),
    sa.CheckConstraint(f"resolution_action IS NULL OR resolution_action IN {_ACTIONS}", name=op.f('ck_triage_decisions_resolution_action_valid')),
    sa.CheckConstraint("(status = 'resolved') = (resolved_at IS NOT NULL)", name=op.f('ck_triage_decisions_resolved_at_set')),
    sa.ForeignKeyConstraint(['result_id'], ['triage_results.id'], name=op.f('fk_triage_decisions_result_id_triage_results'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['resolution_result_id'], ['triage_results.id'], name=op.f('fk_triage_decisions_resolution_result_id_triage_results'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_triage_decisions'))
    )
    op.create_index(op.f('ix_triage_decisions_result_id'), 'triage_decisions', ['result_id'], unique=False)
    op.create_index(op.f('ix_triage_decisions_run_id'), 'triage_decisions', ['run_id'], unique=False)
    op.create_index('ix_triage_decisions_status_created_at', 'triage_decisions', ['status', 'created_at'], unique=False)
    op.create_index('uq_triage_decisions_pending_gmail_id', 'triage_decisions', ['gmail_id'], unique=True, postgresql_where=sa.text("status = 'pending'"))

    op.add_column('worker_state', sa.Column('last_failure_reason', sa.String(length=32), nullable=True))
    op.add_column('worker_state', sa.Column('last_failure_cause', sa.String(length=64), nullable=True))
    op.add_column('worker_state', sa.Column('last_failure_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('worker_state', 'last_failure_at')
    op.drop_column('worker_state', 'last_failure_cause')
    op.drop_column('worker_state', 'last_failure_reason')
    op.drop_table('triage_decisions')
    op.drop_column('triage_results', 'guardrail_signals')
    op.execute("UPDATE triage_results SET status = 'needs_review' WHERE status = 'quarantined'")
    op.execute("UPDATE triage_results SET source = 'none' WHERE source = 'guardrail'")
    op.execute("UPDATE triage_results SET source = 'agent' WHERE source = 'user'")
    _replace_checks(
        "'applied', 'dry_run', 'no_match', 'needs_review', 'failed'",
        "'keyword', 'agent', 'none'",
    )
