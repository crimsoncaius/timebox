"""Keep Day inverses private and separate from public run receipts."""

import sqlalchemy as sa

from alembic import op

revision = "053_day_action_undo"
down_revision = "052_ambient_turns"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("assistant_ambient_turns", sa.Column("day_undo", sa.JSON(), nullable=True))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM assistant_ambient_turns WHERE day_undo IS NOT NULL LIMIT 1")):
        raise RuntimeError("Day actions still have saved Undo records.")
    op.drop_column("assistant_ambient_turns", "day_undo")
