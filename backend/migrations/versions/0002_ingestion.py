"""Allow unresolved snapshots and persist provenance, admissions and retry identity."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002"
down_revision = "0001"


def upgrade():
    for name in ("branch", "commit_sha"):
        op.alter_column("snapshots", name, nullable=True)
    op.add_column("snapshots", sa.Column("tree_sha", sa.String()))
    op.drop_constraint("snapshot_status", "snapshots", type_="check")
    op.create_check_constraint("snapshot_status", "snapshots",
        "status IN ('queued','ingesting','ingested','indexing','ready','outdated','failed')")
    op.add_column("source_files", sa.Column("blob_sha", sa.String()))
    for name in ("sanitized", "modified"):
        op.add_column("source_files", sa.Column(name, sa.Boolean()))
    op.create_table("idempotency_keys",
        sa.Column("workspace_id", sa.Uuid(), primary_key=True),
        sa.Column("route", sa.String(), primary_key=True),
        sa.Column("key", sa.String(), primary_key=True),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("body_digest", sa.String(), nullable=False),
        sa.Column("result_json", JSONB(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id", "repository_id"], ["repositories.workspace_id", "repositories.id"]))
    op.create_table("ingestion_usage",
        sa.Column("scope", sa.String(), primary_key=True),
        sa.Column("bucket", sa.DateTime(timezone=True), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False))


def downgrade():
    # Fail transactionally if existing snapshots cannot be represented in 0001.
    for name in ("branch", "commit_sha"):
        op.alter_column("snapshots", name, nullable=False)
    op.drop_constraint("snapshot_status", "snapshots", type_="check")
    op.create_check_constraint("snapshot_status", "snapshots",
        "status IN ('queued','indexing','ready','outdated','failed')")
    op.drop_column("snapshots", "tree_sha")
    for name in ("blob_sha", "sanitized", "modified"):
        op.drop_column("source_files", name)
    op.drop_table("idempotency_keys")
    op.drop_table("ingestion_usage")
