"""catalog_guards

Revision ID: 31c69a99abb9
Revises: e54316c5355c
Create Date: 2026-12-25 12:28:47.652305

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '31c69a99abb9'
down_revision: Union[str, Sequence[str], None] = 'e54316c5355c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('catalog_guards',
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('target_id', sa.Uuid(), nullable=False),
    sa.Column('revision', sa.Uuid(), nullable=False),
    sa.PrimaryKeyConstraint('project_id', 'kind', 'target_id', name=op.f('pk_catalog_guards'))
    )


def downgrade() -> None:
    raise NotImplementedError("Удаление версий каталога нарушает защиту активных операций")
