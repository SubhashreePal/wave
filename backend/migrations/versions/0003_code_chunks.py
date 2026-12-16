"""Persist offset-aware chunks owned by the snapshot's original source."""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"


def upgrade():
    op.create_unique_constraint("uq_source_snapshot_id", "source_files", ["snapshot_id", "id"])
    op.create_table(
        "code_chunks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("source_file_id", sa.Uuid(), nullable=False),
        sa.Column("symbol", sa.String()),
        sa.Column("symbol_type", sa.String()),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(), nullable=False),
        sa.Column("chunker_version", sa.String(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id", "source_file_id"], ["source_files.snapshot_id", "source_files.id"],
                                ondelete="CASCADE", name="fk_chunk_source"),
        sa.UniqueConstraint("snapshot_id", "source_file_id", "start_offset", name="uq_chunk_start"),
        sa.CheckConstraint("start_line >= 1 AND end_line >= start_line AND start_offset >= 0 "
                           "AND end_offset > start_offset AND token_count BETWEEN 1 AND 512", name="chunk_bounds"),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM code_chunks)")):
        raise RuntimeError("Remove semantic indexes through scoped cleanup before downgrading")
    op.drop_table("code_chunks")
    op.drop_constraint("uq_source_snapshot_id", "source_files", type_="unique")
