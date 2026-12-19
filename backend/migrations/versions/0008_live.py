"""Bounded AI grants and durable usage across workspace cleanup."""
import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade():
    op.add_column("workspaces", sa.Column("live_until", sa.DateTime(timezone=True)))
    op.create_table("ai_usage",
                    sa.Column("day", sa.String(), primary_key=True),
                    sa.Column("subject", sa.String(), primary_key=True),
                    sa.Column("requests", sa.Integer(), nullable=False),
                    sa.Column("tokens", sa.Integer(), nullable=False))


def downgrade():
    op.drop_table("ai_usage")
    op.drop_column("workspaces", "live_until")
