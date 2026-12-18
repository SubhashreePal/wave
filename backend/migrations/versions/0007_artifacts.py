"""Snapshot-owned generated tests and learning roadmaps."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007"
down_revision = "0006"


def create(name, prefix, *fields):
    op.create_table(
        name, sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("commit_sha", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("warnings_json", JSONB, nullable=False),
        sa.Column("tokens", sa.Integer()),
        sa.ForeignKeyConstraint(["job_id", "snapshot_id"], ["jobs.id", "jobs.snapshot_id"], name=f"fk_{prefix}_job"),
        *fields,
    )
    op.create_index(f"ix_{name}_snapshot_id", name, ["snapshot_id"])


def upgrade():
    create("generated_tests", "test",
           sa.Column("source_file_id", sa.Uuid(), nullable=False),
           *(sa.Column(k, sa.String(), nullable=False) for k in
             ("source_hash", "blob_sha", "file_path", "symbol", "syntax_status", "execution_status")),
           sa.Column("start_line", sa.Integer(), nullable=False), sa.Column("end_line", sa.Integer(), nullable=False),
           sa.Column("code", sa.String()), sa.Column("assumptions_json", JSONB, nullable=False),
           sa.Column("validation_json", JSONB, nullable=False),
           sa.ForeignKeyConstraint(["snapshot_id", "source_file_id"], ["source_files.snapshot_id", "source_files.id"],
                                   name="fk_test_source"),
           sa.CheckConstraint("execution_status = 'not_run'", name="no_test_execution"))
    create("roadmaps", "roadmap",
           sa.Column("review_id", sa.Uuid(), nullable=False), sa.Column("partial_review", sa.Boolean(), nullable=False),
           sa.Column("topics_json", JSONB, nullable=False),
           sa.ForeignKeyConstraint(["review_id", "snapshot_id"], ["reviews.id", "reviews.snapshot_id"],
                                   name="fk_roadmap_review"))
    op.create_index("ix_roadmaps_review_id", "roadmaps", ["review_id"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM generated_tests) OR EXISTS (SELECT FROM roadmaps)")):
        raise RuntimeError("Use scoped cleanup before downgrade")
    op.drop_table("roadmaps")
    op.drop_table("generated_tests")
