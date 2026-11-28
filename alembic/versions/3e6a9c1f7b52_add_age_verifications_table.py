"""add age verifications table

Every server that verified a user, one row per user per server. users.server only kept the most
recent one, so /database get refused every earlier server. The rows go with the user.

The backfill takes what is already known: successful join_history entries (by guild id), and the
users.server name where exactly one server has that name. It skips pairs that are already there, so
it is safe to run after the bot's create_all() made the table and started filling it.

Revision ID: 3e6a9c1f7b52
Revises: 8f3b2d6e1a47
Create Date: 2026-11-28 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '3e6a9c1f7b52'
down_revision: Union[str, None] = '8f3b2d6e1a47'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table('age_verifications'):
        op.create_table(
            'age_verifications',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('uid', sa.BigInteger(), sa.ForeignKey('users.uid', ondelete='CASCADE'), nullable=False),
            sa.Column('guild', sa.BigInteger(), nullable=False),
            sa.Column('guild_name', sa.String(length=1024), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column('last_verified_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint('uid', 'guild', name='uq_age_verifications_uid_guild'),
        )
        op.create_index('ix_age_verifications_guild', 'age_verifications', ['guild'])

    # join_history.status is stored by enum name: SUCCESS, and VERIFIED for an ID verification.
    op.execute(sa.text("""
        INSERT INTO age_verifications (uid, guild, guild_name, created_at, last_verified_at)
        SELECT jh.uid, jh.gid, MAX(s.name),
               MIN(COALESCE(jh.verification_date, jh.created_date, CURRENT_TIMESTAMP)),
               MAX(COALESCE(jh.verification_date, jh.created_date, CURRENT_TIMESTAMP))
        FROM join_history jh
        LEFT JOIN servers s ON s.guild = jh.gid
        WHERE jh.status IN ('SUCCESS', 'VERIFIED')
          AND NOT EXISTS (SELECT 1 FROM age_verifications av WHERE av.uid = jh.uid AND av.guild = jh.gid)
        GROUP BY jh.uid, jh.gid
    """))
    op.execute(sa.text("""
        INSERT INTO age_verifications (uid, guild, guild_name, created_at, last_verified_at)
        SELECT u.uid, s.guild, s.name, COALESCE(u.entry, CURRENT_TIMESTAMP), COALESCE(u.entry, CURRENT_TIMESTAMP)
        FROM users u
        JOIN servers s ON s.name = u.server
        WHERE u.server IS NOT NULL
          AND (SELECT COUNT(*) FROM servers s2 WHERE s2.name = u.server) = 1
          AND NOT EXISTS (SELECT 1 FROM age_verifications av WHERE av.uid = u.uid AND av.guild = s.guild)
    """))


def downgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table('age_verifications'):
        return
    op.drop_index('ix_age_verifications_guild', table_name='age_verifications')
    op.drop_table('age_verifications')
