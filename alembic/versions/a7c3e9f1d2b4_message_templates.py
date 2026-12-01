"""message templates: move the fixed openings into the messages, and the DM toggle into the destination

The join and verification completed messages used to start with a fixed opening the bot added in front of the
stored text ("Welcome {user}! " and "Welcome to {server} {user}! "). Servers now write the whole message with
placeholders (classes.templating), so the opening is added to every stored message once, and members see exactly
what they saw before.

DM_VERIFICATION_COMPLETED_MESSAGE added a DM copy of the verification completed message. It became the BOTH (or DM)
value of VERIFICATION_COMPLETED_MESSAGE_DESTINATION (classes.messagedestination):
- message on and DM toggle on: BOTH, a DM as well as the channel message, as before;
- message off and DM toggle on: DM, and the message is switched on, which was the DM-only welcome.
The toggle rows are then removed.

Revision ID: a7c3e9f1d2b4
Revises: 3e6a9c1f7b52
Create Date: 2026-12-01 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a7c3e9f1d2b4'
down_revision: Union[str, None] = '3e6a9c1f7b52'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OPENINGS = {
    "SERVER_JOIN_MESSAGE"            : "Welcome {user}! ",
    "VERIFICATION_COMPLETED_MESSAGE" : "Welcome to {server} {user}! ",
}
ON_VALUES = {"ENABLED", "TRUE", "1", "ON"}
DM_TOGGLE = "DM_VERIFICATION_COMPLETED_MESSAGE"
SEND_TOGGLE = "SEND_VERIFICATION_COMPLETED_MESSAGE"
DESTINATION = "VERIFICATION_COMPLETED_MESSAGE_DESTINATION"

config = sa.table("config",
                  sa.column("id", sa.Integer), sa.column("guild", sa.BigInteger),
                  sa.column("key", sa.String), sa.column("value", sa.String))


def _is_on(value) -> bool:
    return str(value).strip().upper() in ON_VALUES


def _set(conn, guild: int, key: str, value: str) -> None:
    if conn.execute(sa.select(config.c.id).where(config.c.guild == guild, config.c.key == key)).first() :
        conn.execute(config.update().where(config.c.guild == guild, config.c.key == key).values(value=value))
    else :
        conn.execute(config.insert().values(guild=guild, key=key, value=value))


def upgrade_messages(conn) -> None:
    """The data change, kept apart from upgrade() so a test can run it on its own database."""
    for key, opening in OPENINGS.items() :
        for row_id, value in conn.execute(sa.select(config.c.id, config.c.value).where(config.c.key == key)).all() :
            conn.execute(config.update().where(config.c.id == row_id).values(value=opening + (value or "")))

    for guild, value in conn.execute(sa.select(config.c.guild, config.c.value).where(config.c.key == DM_TOGGLE)).all() :
        if not _is_on(value) :
            continue
        send = conn.execute(sa.select(config.c.value).where(config.c.guild == guild, config.c.key == SEND_TOGGLE)).scalar()
        # The bot treats a missing SEND toggle as on.
        if send is None or _is_on(send) :
            _set(conn, guild, DESTINATION, "BOTH")
        else :
            _set(conn, guild, DESTINATION, "DM")
            _set(conn, guild, SEND_TOGGLE, "ENABLED")
    conn.execute(config.delete().where(config.c.key == DM_TOGGLE))


def downgrade_messages(conn) -> None:
    for key, opening in OPENINGS.items() :
        for row_id, value in conn.execute(sa.select(config.c.id, config.c.value).where(config.c.key == key)).all() :
            if value and value.startswith(opening) :
                conn.execute(config.update().where(config.c.id == row_id).values(value=value[len(opening):]))

    for guild, value in conn.execute(sa.select(config.c.guild, config.c.value).where(config.c.key == DESTINATION)).all() :
        dm_copy = str(value).upper() in ("BOTH", "DM")
        _set(conn, guild, DM_TOGGLE, "ENABLED" if dm_copy else "DISABLED")
        if str(value).upper() == "DM" :
            _set(conn, guild, SEND_TOGGLE, "DISABLED")
    # BOTH doesn't exist before this revision, and DM meant DM-only through the two toggles above.
    conn.execute(config.delete().where(config.c.key == DESTINATION))


def upgrade() -> None:
    upgrade_messages(op.get_bind())


def downgrade() -> None:
    downgrade_messages(op.get_bind())
