"""Account confirmation policy and conversation lifecycle."""
import sqlalchemy as sa

from alembic import op

revision = "058_assistant_controls"
down_revision = "057_assistant_notifications"
branch_labels = depends_on = None
CONTEXT = "nullif(current_setting('timebox.account_id', true), '')::uuid"


def upgrade():
    connection = op.get_bind()
    scoped = connection.dialect.name == "postgresql" and any(
        col["name"] == "account_id" for col in sa.inspect(connection).get_columns("assistant_attempts")
    )
    owner = [sa.Column("account_id", sa.Uuid(), sa.ForeignKey("accounts.id"), primary_key=True,
                       server_default=sa.text(CONTEXT))] if scoped else []
    op.create_table(
        "assistant_preferences", *owner,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("categories", sa.JSON(), nullable=False),
        sa.Column("paused_until", sa.DateTime(timezone=True)),
        sa.Column("version", sa.BigInteger(), nullable=False),
    )
    if scoped:
        op.execute("ALTER TABLE assistant_preferences ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE assistant_preferences FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY planner_owner ON assistant_preferences USING (account_id = {CONTEXT}) "
                   f"WITH CHECK (account_id = {CONTEXT})")
        op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON assistant_preferences TO planner")
    op.add_column("assistant_conversations", sa.Column("ask_before", sa.Boolean(), nullable=False, server_default=sa.false()))
    for name in ("archived_at", "deleted_at"):
        op.add_column("assistant_conversations", sa.Column(name, sa.DateTime(timezone=True)))


def downgrade():
    for name in ("ask_before", "archived_at", "deleted_at"):
        op.drop_column("assistant_conversations", name)
    op.drop_table("assistant_preferences")
