"""Private strength log in each owner's locked activity state."""
import sqlalchemy as sa

from alembic import op

revision = "056_workouts"
down_revision = "055_assistant_access"
branch_labels = depends_on = None


def upgrade():
    op.add_column("activity_state", sa.Column("workouts", sa.JSON()))


def downgrade():
    op.drop_column("activity_state", "workouts")
