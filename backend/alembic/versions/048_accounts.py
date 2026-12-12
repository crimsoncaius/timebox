"""Separate internal planner identities from provider identities and pending invitations."""

import sqlalchemy as sa

from alembic import op

revision = "048_accounts"
down_revision = "047_assistant_resume"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "accounts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("supabase_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("google_subject", sa.Text(), nullable=False, unique=True),
        sa.Column("email", sa.Text(), nullable=False, unique=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('active', 'suspended', 'pending_deletion')", name="ck_account_status"),
    )
    op.create_table(
        "account_invitations",
        sa.Column("email", sa.Text(), primary_key=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("account_invitations")
    op.drop_table("accounts")
