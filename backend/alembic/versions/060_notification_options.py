"""Delivery options and scheduled occurrences share the existing planner isolation."""

import sqlalchemy as sa
from alembic import op

revision = "060_notification_options"
down_revision = "059_assistant_delivery"
branch_labels = None
depends_on = None
FIELDS = {
    "assistant_preferences": ["notifications"],
    "assistant_devices": ["overrides"],
    "assistant_notifications": ["event", "delivery"],
}


def upgrade():
    for table, names in FIELDS.items():
        for name in names:
            op.add_column(table, sa.Column(name, sa.JSON()))
    op.add_column("assistant_notifications", sa.Column("delivered_at", sa.DateTime(timezone=True)))


def downgrade():
    op.drop_column("assistant_notifications", "delivered_at")
    for table, names in FIELDS.items():
        for name in names:
            op.drop_column(table, name)
