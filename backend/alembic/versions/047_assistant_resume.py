"""Persist explicit Assistant conversation selection across devices."""

import sqlalchemy as sa

from alembic import op

revision = "047_assistant_resume"
down_revision = "046_stream_D_assistant_summary"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("assistant_conversations", sa.Column("resumed_at", sa.DateTime(timezone=True)))


def downgrade():
    op.drop_column("assistant_conversations", "resumed_at")
