"""Add shared cart drafts without changing individual carts."""
from alembic import op
import sqlalchemy as sa

revision = "0002_group_carts"
down_revision = "0001_chat_sessions"


def upgrade():
    op.create_table(
        "group_carts",
        sa.Column("code", sa.String(48), primary_key=True),
        sa.Column("host", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("restaurant", sa.String(64), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("budget", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("members", sa.JSON(), nullable=False),
        sa.Column("expires", sa.DateTime(timezone=True), nullable=False),
        if_not_exists=True,
    )
    op.create_index("ix_group_carts_expires", "group_carts", ["expires"], if_not_exists=True)


def downgrade():
    op.drop_table("group_carts")
