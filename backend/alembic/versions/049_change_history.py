"""Keep command effects independent of the current planner records."""

import sqlalchemy as sa

from alembic import op

revision = "049_change_history"
down_revision = "048_accounts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "change_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("review_id", sa.Integer(), sa.ForeignKey("assistant_tracking_reviews.id"), unique=True),
        sa.Column("failure_id", sa.String(36), sa.ForeignKey("quick_tracking_failures.id"), unique=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "change_history_tasks",
        sa.Column("task_id", sa.Integer(), primary_key=True),
        sa.Column("history_id", sa.Integer(), sa.ForeignKey("change_history.id"), primary_key=True),
    )


def downgrade():
    op.drop_table("change_history_tasks")
    op.drop_table("change_history")
