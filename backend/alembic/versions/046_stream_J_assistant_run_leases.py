"""Assistant run leases: cross-worker run ownership and stop requests (ADR 0023)."""
import sqlalchemy as sa

from alembic import op

revision = "046_stream_J_assistant_run_leases"
down_revision = "046_stream_G_domain_proposals"
branch_labels = None
depends_on = None


def upgrade():
    # Existing running rows keep NULL leases; startup recovery treats them as
    # abandoned, exactly as the single-worker recovery did.
    with op.batch_alter_table("assistant_attempts") as batch:
        batch.add_column(sa.Column("owner", sa.String(96), nullable=True))
        batch.add_column(sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("stop_requested_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    with op.batch_alter_table("assistant_attempts") as batch:
        batch.drop_column("stop_requested_at")
        batch.drop_column("lease_expires_at")
        batch.drop_column("owner")
