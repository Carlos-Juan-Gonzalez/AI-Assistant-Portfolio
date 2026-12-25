"""worker state

Creates worker_state: one row per worker task and mode (dry run or real),
written by the worker itself. The downgrade drops it: the next pass would go
over the whole inbox again, skipping the emails already applied.

Revision ID: e2b94d70c518
Revises: c5d81f0a6b27
Create Date: 2026-12-25 14:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'e2b94d70c518'
down_revision: str | Sequence[str] | None = 'c5d81f0a6b27'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('worker_state',
    sa.Column('task', sa.String(length=64), nullable=False),
    sa.Column('dry_run', sa.Boolean(), nullable=False),
    sa.Column('last_successful_run', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_status', sa.String(length=16), nullable=False),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("last_status IN ('running', 'succeeded', 'failed', 'interrupted')", name=op.f('ck_worker_state_last_status_valid')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_worker_state')),
    sa.UniqueConstraint('task', 'dry_run', name=op.f('uq_worker_state_task_dry_run'))
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('worker_state')
