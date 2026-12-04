"""music scenes: per-song scene and picture

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-04 02:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '0008'
down_revision: Union[str, None] = '0007'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('music_assets', schema=None) as batch_op:
        batch_op.add_column(sa.Column('scene', sa.String(length=30), nullable=True))
        batch_op.add_column(sa.Column('image_id', sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('music_assets', schema=None) as batch_op:
        batch_op.drop_column('image_id')
        batch_op.drop_column('scene')
