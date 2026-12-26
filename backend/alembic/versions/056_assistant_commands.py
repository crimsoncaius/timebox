"""Account-scoped Assistant command receipts, including work awaiting a worker."""
import sqlalchemy as sa

from alembic import op

revision = "056_assistant_commands"
down_revision = "055_assistant_access"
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
    op.create_table(
        "assistant_commands", *owner,
        sa.Column("run_id", sa.String(36), primary_key=True),
        sa.Column("conversation_id", sa.String(36)),
        sa.Column("request", sa.JSON(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("timezone", sa.Text(), nullable=False),
        sa.Column("cursor", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("owner", sa.String(96)),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("stop_requested", sa.Boolean(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.Column("error", sa.Text()),
        sa.Column("events", sa.JSON()),
    )
    prefix = ["account_id"] if scoped else []
    op.create_index("ix_assistant_commands_queue", "assistant_commands", [*prefix, "status", "accepted_at"])
    if scoped:
        op.execute("ALTER TABLE assistant_commands ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE assistant_commands FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY planner_owner ON assistant_commands USING (account_id = {CONTEXT}) "
                   f"WITH CHECK (account_id = {CONTEXT})")
        op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON assistant_commands TO planner")


def downgrade():
    connection = op.get_bind()
    # Fail closed under forced RLS, even if the migration role cannot see all accounts.
    if connection.dialect.name == "postgresql":
        op.execute("LOCK TABLE assistant_commands IN ACCESS EXCLUSIVE MODE")
        op.execute("ALTER TABLE assistant_commands DISABLE ROW LEVEL SECURITY")
    if connection.scalar(sa.text("SELECT 1 FROM assistant_commands LIMIT 1")):
        raise RuntimeError("Archive Assistant command receipts before downgrading.")
    op.drop_table("assistant_commands")
