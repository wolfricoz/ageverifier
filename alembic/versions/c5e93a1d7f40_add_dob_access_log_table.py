"""add dob access log table

One row per API read of a decrypted date of birth (who asked, when, through what), never the date of
birth itself. The rows go with the user and are pruned after a year by the daily retention task. Skips
the create when the bot's create_all() already made the table.

Revision ID: c5e93a1d7f40
Revises: b7d41e9c2a63
Create Date: 2026-12-03 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'c5e93a1d7f40'
down_revision: Union[str, None] = 'b7d41e9c2a63'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table('dob_access_log'):
        return
    op.create_table(
        'dob_access_log',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('uid', sa.BigInteger(), sa.ForeignKey('users.uid', ondelete='CASCADE'), nullable=False),
        sa.Column('viewer', sa.BigInteger(), nullable=True),
        sa.Column('source', sa.String(length=64), nullable=False),
        sa.Column('accessed_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_dob_access_log_uid', 'dob_access_log', ['uid'])
    op.create_index('ix_dob_access_log_accessed_at', 'dob_access_log', ['accessed_at'])


def downgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table('dob_access_log'):
        return
    op.drop_index('ix_dob_access_log_accessed_at', table_name='dob_access_log')
    op.drop_index('ix_dob_access_log_uid', table_name='dob_access_log')
    op.drop_table('dob_access_log')
