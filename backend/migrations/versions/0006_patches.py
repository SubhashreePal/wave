"""Single-file proposals and LangGraph approval checkpoints."""
import sqlalchemy as sa
from alembic import op
from langgraph.checkpoint.postgres import PostgresSaver
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006"
down_revision = "0005"


def upgrade():
    # The official setup runs CREATE INDEX CONCURRENTLY. It is safe to resume.
    with op.get_context().autocommit_block():
        PostgresSaver(op.get_bind().connection.driver_connection).setup()
    op.create_unique_constraint("uq_finding_snapshot", "findings", ["id", "snapshot_id"])
    op.create_table(
        "patches", sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("finding_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("graph_thread_id", sa.String(), nullable=False, unique=True),
        *(sa.Column(k, sa.String(), nullable=False) for k in
          ("commit_sha", "source_hash", "blob_sha", "applicability_status", "approval_status")),
        *(sa.Column(k, sa.String()) for k in ("diff", "digest", "approved_digest", "explanation")),
        sa.Column("details", JSONB, nullable=False), sa.Column("validation", JSONB, nullable=False),
        sa.Column("validated_at", sa.DateTime(timezone=True)), sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["finding_id", "snapshot_id"], ["findings.id", "findings.snapshot_id"],
                                name="fk_patch_finding"),
        sa.ForeignKeyConstraint(["job_id", "snapshot_id"], ["jobs.id", "jobs.snapshot_id"], name="fk_patch_job"),
        sa.CheckConstraint("approval_status IN ('unavailable','pending','approved','rejected')", name="patch_decision"),
        sa.CheckConstraint("approval_status != 'approved' OR (approved_digest IS NOT NULL AND "
                           "digest IS NOT NULL AND approved_digest = digest AND decided_at IS NOT NULL "
                           "AND applicability_status = 'valid')", name="approved_digest_match"),
    )
    for key in ("finding_id", "snapshot_id"):
        op.create_index("ix_patches_" + key, "patches", [key])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM patches)")):
        raise RuntimeError("Clean up patches through workspace deletion first")
    op.drop_table("patches")
    op.drop_constraint("uq_finding_snapshot", "findings", type_="unique")
    # Leave independently managed checkpointer tables intact.
