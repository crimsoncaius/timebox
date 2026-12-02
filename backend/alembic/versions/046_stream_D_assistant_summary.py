"""Retain the rolling Assistant Conversation summary."""

import sqlalchemy as sa

from alembic import op

revision = "046_stream_D_assistant_summary"
down_revision = "046_stream_J_assistant_run_leases"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("assistant_conversations", sa.Column("context_summary", sa.Text(), nullable=True))
    op.add_column("assistant_conversations", sa.Column("summarized_through", sa.Integer(), nullable=True))


def downgrade():
    op.drop_column("assistant_conversations", "summarized_through")
    op.drop_column("assistant_conversations", "context_summary")
