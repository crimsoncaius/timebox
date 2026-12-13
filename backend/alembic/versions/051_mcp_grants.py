"""Persist client registrations, pending approvals and independent OAuth grants."""

import sqlalchemy as sa

from alembic import op

revision = "051_mcp_grants"
down_revision = "050_account_controls"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mcp_clients",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("redirects", sa.JSON(), nullable=False),
    )
    for table in ("mcp_requests", "mcp_grants"):
        pending = table == "mcp_requests"
        columns = (
            [sa.Column("state", sa.String()), sa.Column("write_requested", sa.Boolean(), nullable=False)]
            if pending
            else [
                sa.Column("can_write", sa.Boolean(), nullable=False),
                sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
                sa.Column("access_expires_at", sa.DateTime(timezone=True)),
                sa.Column("code_hash", sa.String(), unique=True),
                sa.Column("access_hash", sa.String(), unique=True),
                sa.Column("planner_hash", sa.String(), unique=True),
                sa.Column("refresh_hash", sa.String(), unique=True),
            ]
        )
        op.create_table(
            table,
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column(
                "account_id",
                sa.Uuid(),
                sa.ForeignKey("accounts.id", ondelete="CASCADE"),
                nullable=pending,
                index=True,
            ),
            sa.Column("client_id", sa.Uuid(), sa.ForeignKey("mcp_clients.id"), nullable=False),
            sa.Column("redirect_uri", sa.String(), nullable=False),
            sa.Column("challenge", sa.String(), nullable=False),
            sa.Column("resource", sa.String(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
            *columns,
        )
    revoke = """
        DELETE FROM mcp_requests WHERE account_id = NEW.id;
        DELETE FROM mcp_grants WHERE account_id = NEW.id;
    """
    trigger = """
        CREATE TRIGGER revoke_mcp_grants AFTER UPDATE OF status ON accounts
        FOR EACH ROW WHEN (NEW.status <> 'active')
    """
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"""
            CREATE FUNCTION revoke_mcp_grants() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN {revoke} RETURN NEW; END; $$
        """)
        op.execute(trigger + " EXECUTE FUNCTION revoke_mcp_grants()")
    else:
        op.execute(f"{trigger} BEGIN {revoke} END")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER revoke_mcp_grants ON accounts")
        op.execute("DROP FUNCTION revoke_mcp_grants()")
    else:
        op.execute("DROP TRIGGER revoke_mcp_grants")
    op.drop_table("mcp_grants")
    op.drop_table("mcp_requests")
    op.drop_table("mcp_clients")
