"""foundation

Revision ID: 0001
Revises:
Create Date: 2026-12-15 12:38:26.309835

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '0001'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('workspaces',
    sa.Column('session_hash', sa.String(), nullable=False),
    sa.Column('live_enabled', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('session_hash')
    )
    op.create_index(op.f('ix_workspaces_expires_at'), 'workspaces', ['expires_at'], unique=False)
    op.create_table('repositories',
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('owner', sa.String(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('active_snapshot_id', sa.Uuid(), nullable=True),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id', 'id')
    )
    op.create_index(op.f('ix_repositories_active_snapshot_id'), 'repositories', ['active_snapshot_id'], unique=False)
    op.create_index(op.f('ix_repositories_workspace_id'), 'repositories', ['workspace_id'], unique=False)
    op.create_index('uq_live_repository', 'repositories', ['workspace_id', sa.literal_column('lower(owner)'), sa.literal_column('lower(name)')], unique=True, postgresql_where=sa.text('deleted_at IS NULL'))
    op.create_table('snapshots',
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('repository_id', sa.Uuid(), nullable=False),
    sa.Column('branch', sa.String(), nullable=False),
    sa.Column('commit_sha', sa.String(), nullable=False),
    sa.Column('status', sa.String(), server_default='queued', nullable=False),
    sa.Column('coverage_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('summary_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('embedding_version', sa.String(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('queued','indexing','ready','outdated','failed')", name='snapshot_status'),
    sa.ForeignKeyConstraint(['workspace_id', 'repository_id'], ['repositories.workspace_id', 'repositories.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('repository_id', 'id'),
    sa.UniqueConstraint('workspace_id', 'id')
    )
    op.create_index(op.f('ix_snapshots_commit_sha'), 'snapshots', ['commit_sha'], unique=False)
    op.create_index(op.f('ix_snapshots_repository_id'), 'snapshots', ['repository_id'], unique=False)
    # Both tables must exist before adding the reverse ownership constraint.
    op.create_foreign_key('fk_active_snapshot', 'repositories', 'snapshots',
                          ['id', 'active_snapshot_id'], ['repository_id', 'id'])
    op.create_table('jobs',
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('snapshot_id', sa.Uuid(), nullable=True),
    sa.Column('type', sa.String(), nullable=False),
    sa.Column('status', sa.String(), server_default='queued', nullable=False),
    sa.Column('stage', sa.String(), nullable=True),
    sa.Column('input_json', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('result_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('error_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('lease_owner', sa.String(), nullable=True),
    sa.Column('lease_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('next_attempt_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('queued','running','succeeded','partial','failed')", name='job_status'),
    sa.CheckConstraint('attempts >= 0', name='nonnegative_attempts'),
    sa.ForeignKeyConstraint(['workspace_id', 'snapshot_id'], ['snapshots.workspace_id', 'snapshots.id'], ),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_job_schedule', 'jobs', ['status', 'next_attempt_at'], unique=False)
    op.create_index(op.f('ix_jobs_lease_until'), 'jobs', ['lease_until'], unique=False)
    op.create_index(op.f('ix_jobs_snapshot_id'), 'jobs', ['snapshot_id'], unique=False)
    op.create_index(op.f('ix_jobs_workspace_id'), 'jobs', ['workspace_id'], unique=False)
    op.create_index('uq_active_job', 'jobs', ['workspace_id'], unique=True, postgresql_where=sa.text("status IN ('queued','running')"))
    op.create_table('source_files',
    sa.Column('snapshot_id', sa.Uuid(), nullable=False),
    sa.Column('path', sa.String(), nullable=False),
    sa.Column('language', sa.String(), nullable=False),
    sa.Column('sanitized_text', sa.String(), nullable=False),
    sa.Column('content_hash', sa.String(), nullable=False),
    sa.Column('line_count', sa.Integer(), nullable=False),
    sa.Column('parse_status', sa.String(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('line_count >= 0', name='nonnegative_lines'),
    sa.ForeignKeyConstraint(['snapshot_id'], ['snapshots.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('snapshot_id', 'path')
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('source_files')
    op.drop_index('uq_active_job', table_name='jobs', postgresql_where=sa.text("status IN ('queued','running')"))
    op.drop_index(op.f('ix_jobs_workspace_id'), table_name='jobs')
    op.drop_index(op.f('ix_jobs_snapshot_id'), table_name='jobs')
    op.drop_index(op.f('ix_jobs_lease_until'), table_name='jobs')
    op.drop_index('ix_job_schedule', table_name='jobs')
    op.drop_table('jobs')
    op.drop_index(op.f('ix_snapshots_repository_id'), table_name='snapshots')
    op.drop_index(op.f('ix_snapshots_commit_sha'), table_name='snapshots')
    op.drop_constraint('fk_active_snapshot', 'repositories', type_='foreignkey')
    op.drop_table('snapshots')
    op.drop_index('uq_live_repository', table_name='repositories', postgresql_where=sa.text('deleted_at IS NULL'))
    op.drop_index(op.f('ix_repositories_workspace_id'), table_name='repositories')
    op.drop_index(op.f('ix_repositories_active_snapshot_id'), table_name='repositories')
    op.drop_table('repositories')
    op.drop_index(op.f('ix_workspaces_expires_at'), table_name='workspaces')
    op.drop_table('workspaces')
