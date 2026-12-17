"""Review reports and findings bound to immutable jobs and source."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005"
down_revision = "0004"


def identity():
    return (sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("snapshot_id", sa.Uuid(), nullable=False))


def upgrade():
    op.add_column("workspaces", sa.Column("last_review_at", sa.DateTime(timezone=True)))
    op.create_unique_constraint("uq_job_snapshot", "jobs", ["id", "snapshot_id"])
    op.create_table(
        "reviews", *identity(),
        sa.Column("job_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("commit_sha", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="queued"),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        *(sa.Column(name, JSONB(), nullable=False) for name in
          ("coverage_json", "warnings_json", "execution_json", "summary_json")),
        sa.ForeignKeyConstraint(["job_id", "snapshot_id"], ["jobs.id", "jobs.snapshot_id"], name="fk_review_job"),
        sa.UniqueConstraint("id", "snapshot_id", name="uq_review_snapshot"),
        sa.CheckConstraint("status IN ('queued','running','succeeded','partial','failed')", name="review_status"),
    )
    op.create_index("ix_reviews_snapshot_id", "reviews", ["snapshot_id"])
    op.create_table(
        "findings", *identity(),
        sa.Column("review_id", sa.Uuid(), nullable=False),
        sa.Column("source_file_id", sa.Uuid(), nullable=False),
        *(sa.Column(name, sa.String(), nullable=False) for name in
          ("dedup_key", "category", "severity", "confidence", "verification_status",
           "evidence", "title", "explanation", "recommendation")),
        *(sa.Column(name, sa.Integer(), nullable=False) for name in ("priority", "start_line", "end_line")),
        sa.Column("impact", sa.String()),
        sa.Column("provenance_json", JSONB(), nullable=False),
        sa.ForeignKeyConstraint(["review_id", "snapshot_id"], ["reviews.id", "reviews.snapshot_id"],
                                name="fk_finding_review", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id", "source_file_id"], ["source_files.snapshot_id", "source_files.id"],
                                name="fk_finding_source"),
        sa.UniqueConstraint("review_id", "dedup_key", name="uq_review_dedup"),
        sa.UniqueConstraint("review_id", "priority", name="uq_review_priority"),
        sa.CheckConstraint("start_line >= 1 AND end_line >= start_line", name="finding_lines"),
    )
    op.create_index("ix_findings_source_file_id", "findings", ["source_file_id"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM reviews)")):
        raise RuntimeError("Remove reviews through scoped cleanup first")
    op.drop_table("findings")
    op.drop_table("reviews")
    op.drop_constraint("uq_job_snapshot", "jobs", type_="unique")
    op.drop_column("workspaces", "last_review_at")
