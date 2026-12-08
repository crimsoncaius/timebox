"""Assistant Day Planning, Google Calendar, Project and Task Type proposals."""
from alembic import op
import sqlalchemy as sa

revision = "046_stream_F_assistant_changes"
down_revision = "045_quick_failures"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "assistant_changes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("assistant_attempts.run_id"), nullable=False, unique=True),
        sa.Column("proposal", sa.JSON(), nullable=False),
        sa.Column("command", sa.JSON(), nullable=False),
        sa.Column("guard", sa.String(64), nullable=False),
        sa.Column("receipt", sa.JSON(), nullable=True),
    )


def downgrade():
    op.drop_table("assistant_changes")
