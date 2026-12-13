"""Account lifecycle, interactive revocation and minimal security events."""

import sqlalchemy as sa

from alembic import op

revision = "050_account_controls"
down_revision = "049_change_history"
branch_labels = None
depends_on = None

timestamps = ("last_sign_in_at", "interactive_revoked_at", "revoked_at", "deletion_requested_at")


def upgrade():
    for column in timestamps:
        op.add_column("accounts", sa.Column(column, sa.DateTime(timezone=True)))
    op.create_table(
        "account_security_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Uuid()),
        sa.Column("account_id", sa.Uuid()),
    )


def downgrade():
    op.drop_table("account_security_events")
    for column in reversed(timestamps):
        op.drop_column("accounts", column)
