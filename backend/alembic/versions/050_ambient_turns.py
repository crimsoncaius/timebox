"""Separate Ambient history and link escalated runs without copying the turn."""

import sqlalchemy as sa

from alembic import op

revision = "050_ambient_turns"
down_revision = "049_change_history"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("assistant_conversations", sa.Column("surface", sa.String(12), nullable=False, server_default="internal"))
    op.create_table(
        "assistant_ambient_turns",
        sa.Column("run_id", sa.String(36), sa.ForeignKey("assistant_attempts.run_id"), primary_key=True),
        sa.Column("origin_id", sa.String(36), sa.ForeignKey("assistant_conversations.id"), nullable=False, index=True),
        sa.Column("quick_request_id", sa.String(36), sa.ForeignKey("assistant_attempts.run_id"), unique=True),
        sa.Column("screen", sa.JSON(), nullable=False),
        sa.Column("destination", sa.String(16)),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM assistant_conversations WHERE surface = 'ambient' LIMIT 1")):
        raise RuntimeError("Downgrade would expose Ambient history as Internal conversations. Archive it first.")
    op.drop_table("assistant_ambient_turns")
    op.drop_column("assistant_conversations", "surface")
