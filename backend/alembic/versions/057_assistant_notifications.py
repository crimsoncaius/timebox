"""Account-wide Notification Centre read, dismissal and lifecycle metadata."""
import sqlalchemy as sa

from alembic import op

revision = "057_assistant_notifications"
down_revision = "056_assistant_commands"
branch_labels = depends_on = None

CONTEXT = "nullif(current_setting('timebox.account_id', true), '')::uuid"


def upgrade():
    connection = op.get_bind()
    scoped = connection.dialect.name == "postgresql" and any(
        c["name"] == "account_id" for c in sa.inspect(connection).get_columns("assistant_attempts")
    )
    # The cutover adds these columns and policies itself for legacy databases.
    owner = [sa.Column("account_id", sa.Uuid(), sa.ForeignKey("accounts.id"), primary_key=True,
                       server_default=sa.text(CONTEXT))] if scoped else []
    prefix = ["account_id"] if scoped else []
    op.create_table(
        "assistant_notifications", *owner,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36)),
        sa.Column("previous_run_id", sa.String(36)),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("state", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True)),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("dismissed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint(*prefix, "run_id"),
    )
    if scoped:
        op.execute("ALTER TABLE assistant_notifications ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE assistant_notifications FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY planner_owner ON assistant_notifications USING (account_id = {CONTEXT}) "
                   f"WITH CHECK (account_id = {CONTEXT})")
        op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON assistant_notifications TO planner")


def downgrade():
    # Only read/dismissal metadata is lost. Source commands and attempts are independent.
    op.drop_table("assistant_notifications")
