"""encrypt verification reason

The ID check reason is written by staff, often with personal details, and is shown in every server the
member joins. It is now stored encrypted (databases.current.EncryptedText). This widens the column to
text, since a token is about 1.4x the plain text, and encrypts the rows already there. A row that is
already a token is left alone, so the upgrade is safe to run again.

Needs the bot's KEY in the environment, like the bot itself.

Revision ID: b7d41e9c2a63
Revises: 3e6a9c1f7b52
Create Date: 2026-12-03 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from cryptography.fernet import InvalidToken

# revision identifiers, used by Alembic.
revision: str = 'b7d41e9c2a63'
down_revision: Union[str, None] = '3e6a9c1f7b52'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _fernet():
    from classes.encryption import Encryption
    return Encryption().fernet


def _is_token(fernet, value: str) -> bool:
    try:
        fernet.decrypt(value.encode())
        return True
    except (InvalidToken, ValueError):
        return False


def upgrade() -> None:
    op.alter_column('verification', 'reason', type_=sa.Text(), existing_type=sa.String(length=1024),
                    existing_nullable=True)
    fernet = _fernet()
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT uid, reason FROM verification WHERE reason IS NOT NULL")).all()
    for uid, reason in rows:
        if _is_token(fernet, reason):
            continue
        bind.execute(sa.text("UPDATE verification SET reason = :reason WHERE uid = :uid"),
                     {"reason": fernet.encrypt(reason.encode()).decode(), "uid": uid})


def downgrade() -> None:
    fernet = _fernet()
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT uid, reason FROM verification WHERE reason IS NOT NULL")).all()
    for uid, reason in rows:
        if not _is_token(fernet, reason):
            continue
        plain = fernet.decrypt(reason.encode()).decode()[:1024]
        bind.execute(sa.text("UPDATE verification SET reason = :reason WHERE uid = :uid"),
                     {"reason": plain, "uid": uid})
    op.alter_column('verification', 'reason', type_=sa.String(length=1024), existing_type=sa.Text(),
                    existing_nullable=True)
