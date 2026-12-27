"""add premium offers table

When a server was shown a premium offer and when someone opened it, so the weekly report can tell which
offers work and no offer is repeated too often. Holds no member data. The rows go with the server.

Revision ID: c5a7e2d94f18
Revises: c5e93a1d7f40
Create Date: 2026-12-27 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'c5a7e2d94f18'
down_revision: Union[str, None] = 'c5e93a1d7f40'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The bot creates missing tables itself (create_all) when it starts, so the table can already be there.
    if sa.inspect(op.get_bind()).has_table('premium_offers'):
        return
    op.create_table(
        'premium_offers',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('guild', sa.BigInteger(), sa.ForeignKey('servers.guild', ondelete='CASCADE'), nullable=False),
        sa.Column('source', sa.String(length=64), nullable=False),
        sa.Column('event', sa.String(length=16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_premium_offers_guild_source', 'premium_offers', ['guild', 'source', 'created_at'])
    op.create_index('ix_premium_offers_created_at', 'premium_offers', ['created_at'])


def downgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table('premium_offers'):
        return
    op.drop_index('ix_premium_offers_created_at', table_name='premium_offers')
    op.drop_index('ix_premium_offers_guild_source', table_name='premium_offers')
    op.drop_table('premium_offers')
