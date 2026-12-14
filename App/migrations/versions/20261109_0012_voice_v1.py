"""Expand-only voice ledger. Rolling old application binaries back keeps rows."""
from alembic import op
from sqlalchemy import Column,String,BigInteger,LargeBinary
revision='20261109_0012'
down_revision='20261108_0011'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('public_voice_budget_v1',Column('scope',String(64),primary_key=True),Column('cap',BigInteger,nullable=False),Column('held',BigInteger,nullable=False),Column('spent',BigInteger,nullable=False))
    op.create_table('public_voice_operation_v1',Column('subject',String(64),primary_key=True),Column('request_id',String(64),primary_key=True),Column('fingerprint',String(64),nullable=False),Column('cache_key',String(64),nullable=False),Column('voice_binding',String(64),nullable=False),Column('reconciliation_sha256',String(64)),Column('scope',String(64),nullable=False),Column('status',String(16),nullable=False),Column('reserved',BigInteger,nullable=False),Column('charged',BigInteger,nullable=False),Column('characters',BigInteger,nullable=False),Column('audio',LargeBinary),Column('created',BigInteger,nullable=False),Column('expires',BigInteger,nullable=False))
    op.create_index('ix_public_voice_operation_v1_cache_key','public_voice_operation_v1',['cache_key'])

def downgrade():
    # Contract/removal is a separate approved release, never part of binary rollback.
    pass
