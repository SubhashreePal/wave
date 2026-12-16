"""Snapshot-pinned conversations and ordered messages."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004"
down_revision = "0003"


def identity():
    return (sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))


def upgrade():
    op.create_table("conversations", *identity(),
                    sa.Column("snapshot_id", sa.Uuid(), sa.ForeignKey("snapshots.id", ondelete="CASCADE"),
                              nullable=False, index=True))
    op.create_table("messages", *identity(),
                    sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("conversations.id", ondelete="CASCADE"),
                              nullable=False),
                    sa.Column("position", sa.Integer(), nullable=False),
                    sa.Column("role", sa.String(), nullable=False),
                    sa.Column("content", sa.String(), nullable=False),
                    sa.Column("citations_json", JSONB(), nullable=False),
                    sa.Column("grounding_status", sa.String()),
                    sa.UniqueConstraint("conversation_id", "position", name="uq_message_position"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM conversations)")):
        raise RuntimeError("Remove conversations through scoped cleanup before downgrading")
    op.drop_table("messages")
    op.drop_table("conversations")
