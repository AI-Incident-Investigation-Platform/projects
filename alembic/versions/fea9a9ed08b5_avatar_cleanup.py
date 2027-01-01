"""avatar_cleanup

Revision ID: fea9a9ed08b5
Revises: 623c584a4204
Create Date: 2027-01-01 14:32:00.852866

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "fea9a9ed08b5"
down_revision: str | Sequence[str] | None = "623c584a4204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "avatar_scans",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("after", sa.String(), nullable=False),
        sa.Column("due", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_avatar_scans")),
    )
    op.create_table(
        "avatars",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "pending",
                "ready",
                "deleting",
                name="avatarstate",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("due", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_avatars")),
    )
    op.create_index(op.f("ix_avatars_due"), "avatars", ["due"], unique=False)


def downgrade() -> None:
    raise NotImplementedError("Dropping avatar tables would lose cleanup records and scan progress")
