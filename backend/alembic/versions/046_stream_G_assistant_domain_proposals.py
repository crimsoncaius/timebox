"""Assistant Habit, Time Goal and settings proposals (ADR 0028)."""
from alembic import op
import sqlalchemy as sa

revision = "046_stream_G_domain_proposals"
down_revision = "046_stream_F_assistant_changes"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("assistant_domain_proposals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("conversation_id", sa.String(36), sa.ForeignKey("assistant_conversations.id"), nullable=False),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("assistant_attempts.run_id"), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("applier", sa.String(8), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("review", sa.JSON(), nullable=False),
        sa.Column("guards", sa.JSON(), nullable=False),
        sa.Column("receipt", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_assistant_domain_proposals_conversation_id", "assistant_domain_proposals", ["conversation_id"])
    op.create_index("ix_assistant_domain_proposals_run_id", "assistant_domain_proposals", ["run_id"])


def downgrade():
    op.drop_table("assistant_domain_proposals")
