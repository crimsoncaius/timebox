"""Account-scoped Assistant delivery and opaque address ownership."""

import sqlalchemy as sa

from alembic import op

revision = "059_assistant_delivery"
down_revision = "058_assistant_controls"
branch_labels = depends_on = None
CONTEXT = "nullif(current_setting('timebox.account_id', true), '')::uuid"


def upgrade():
    connection = op.get_bind()
    scoped = connection.dialect.name == "postgresql" and any(
        col["name"] == "account_id" for col in sa.inspect(connection).get_columns("assistant_attempts")
    )
    owner = (
        [
            sa.Column(
                "account_id",
                sa.Uuid(),
                sa.ForeignKey("accounts.id"),
                primary_key=True,
                server_default=sa.text(CONTEXT),
            )
        ]
        if scoped
        else []
    )
    op.create_table(
        "assistant_devices",
        *owner,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("binding", sa.String(36), nullable=False),
        sa.Column("platform", sa.String(10), nullable=False),
        sa.Column("address", sa.JSON()),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("active_at", sa.DateTime(timezone=True)),
        sa.Column("copies", sa.JSON(), nullable=False),
    )
    # A deployment-wide ownership check. Neither address, account nor device ID
    # is recoverable from this index. All actual subscriptions are RLS scoped.
    op.create_table(
        "push_bindings",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("stamp", sa.String(64), nullable=False),
    )
    if scoped:
        op.execute("ALTER TABLE assistant_devices ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE assistant_devices FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY planner_owner ON assistant_devices USING (account_id = {CONTEXT}) "
            f"WITH CHECK (account_id = {CONTEXT})"
        )
        op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON assistant_devices, push_bindings TO planner")
    op.add_column(
        "assistant_preferences", sa.Column("preview", sa.String(10), nullable=False, server_default="summary")
    )
    op.add_column("assistant_commands", sa.Column("delivery", sa.JSON()))


def downgrade():
    op.drop_column("assistant_commands", "delivery")
    op.drop_column("assistant_preferences", "preview")
    op.drop_table("assistant_devices")
    op.drop_table("push_bindings")
