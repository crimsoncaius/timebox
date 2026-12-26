"""Identify retries from one recurring editor without retaining the submitted text."""
import sqlalchemy as sa

from alembic import op

revision = "058_series_creation"
down_revision = "057_completion_generation"
branch_labels = depends_on = None


def upgrade():
    op.add_column("recurring_templates", sa.Column("creation_id", sa.String(36)))
    op.add_column("recurring_templates", sa.Column("creation_digest", sa.String(64)))
    columns = sa.inspect(op.get_bind()).get_columns("recurring_templates")
    keys = ["account_id"] if any(c["name"] == "account_id" for c in columns) else []
    op.create_index("ix_recurring_templates_creation_id", "recurring_templates", [*keys, "creation_id"], unique=True)


def downgrade():
    op.drop_index("ix_recurring_templates_creation_id", table_name="recurring_templates")
    op.drop_column("recurring_templates", "creation_digest")
    op.drop_column("recurring_templates", "creation_id")
