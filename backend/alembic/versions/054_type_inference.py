"""Guard deferred classification and keep answers local to each planner."""
import sqlalchemy as sa
from alembic import op

revision = "054_type_inference"
down_revision = "053_day_action_undo"
branch_labels = depends_on = None
targets = ("tasks", "recurring_templates", "time_blocks")


def upgrade():
    for table in targets:
        op.add_column(table, sa.Column("inference_token", sa.Text()))
    op.add_column("activity_state", sa.Column("type_preferences", sa.JSON()))


def downgrade():
    op.drop_column("activity_state", "type_preferences")
    for table in targets:
        op.drop_column(table, "inference_token")
