"""notify_project_cleanup

Revision ID: e54316c5355c
Revises: ca19eca6b8eb
Create Date: 2026-12-23 21:23:34.970987

"""
from typing import Sequence, Union

from alembic import op


revision: str = 'e54316c5355c'
down_revision: Union[str, Sequence[str], None] = 'ca19eca6b8eb'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION notify_project_cleanup() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify('project_cleanup', '');
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER notify_project_cleanup
        AFTER INSERT OR UPDATE OF next_attempt_at, finished_at ON project_tombstones
        FOR EACH ROW EXECUTE FUNCTION notify_project_cleanup()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER notify_project_cleanup ON project_tombstones")
    op.execute("DROP FUNCTION notify_project_cleanup()")
