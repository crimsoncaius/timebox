"""Remember which connections can resume previously approved writes."""
import sqlalchemy as sa
from alembic import op

revision = "055_assistant_access"
down_revision = "054_type_inference"
branch_labels = depends_on = None


def upgrade():
    op.add_column("mcp_grants", sa.Column("write_paused", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column("mcp_grants", "write_paused")
