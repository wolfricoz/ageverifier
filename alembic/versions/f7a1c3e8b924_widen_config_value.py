"""widen config value

The model has allowed 10000 characters since April 2025, but no migration ever changed the column, which held
1980 in databases made before that. A longer setting was refused by the database.

Revision ID: f7a1c3e8b924
Revises: c5a7e2d94f18
Create Date: 2026-12-31 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'f7a1c3e8b924'
down_revision: Union[str, None] = 'c5a7e2d94f18'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LENGTH = 10000


def upgrade() -> None:
    columns = {column['name']: column for column in sa.inspect(op.get_bind()).get_columns('config')}
    current = getattr(columns['value']['type'], 'length', None)
    # No length means text. A column that is already this wide or wider is left alone, never made smaller.
    if current is None or current >= LENGTH:
        return
    op.alter_column('config', 'value', existing_type=sa.String(current), type_=sa.String(LENGTH),
                    existing_nullable=False)


def downgrade() -> None:
    # Making it smaller again could cut off settings, and the older code works with the wider column.
    pass
