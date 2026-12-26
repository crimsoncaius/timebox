"""Distinguish a reopened Task from its previous incomplete state."""
import sqlalchemy as sa

from alembic import op

revision = "057_completion_generation"
down_revision = "056_workouts"
branch_labels = depends_on = None


def upgrade():
    op.add_column("tasks", sa.Column("completion_generation", sa.Integer(), nullable=False, server_default="0"))


def downgrade():
    op.drop_column("tasks", "completion_generation")
