"""Join Assistant delivery and recurring series without rewriting either deployment history."""

revision = "061_assistant_series"
down_revision = ("058_series_creation", "060_notification_options")
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
