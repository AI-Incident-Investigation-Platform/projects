"""receipt status rejected

Расширяет чек-констрейнт статусов квитанций выкаток значением `rejected`:
несовместимый дубль (тот же ключ факта, другие данные) теперь пишется
квитанцией, а не только уходит в dead letter (см. docs/design.md).

Расширение констрейнта совместимо с работающими экземплярами: они пишут
только `stored`/`duplicate`, которые проходят и по новой проверке.

Revision ID: ca19eca6b8eb
Revises: 40f64ba0605c
Create Date: 2026-12-02 18:21:24.135694

"""
from typing import Sequence, Union

from alembic import op

revision: str = 'ca19eca6b8eb'
down_revision: Union[str, Sequence[str], None] = '40f64ba0605c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# та же форма выражения, что SQLAlchemy генерирует для не-нативного Enum
CONSTRAINT = (
    "CHECK (((status)::text = ANY ((ARRAY[{values}])::text[])))"
)

STORED_DUPLICATE = (
    "'stored'::character varying, 'duplicate'::character varying"
)
STORED_DUPLICATE_REJECTED = (
    "'stored'::character varying, 'duplicate'::character varying, "
    "'rejected'::character varying"
)


def upgrade() -> None:
    op.execute(
        "ALTER TABLE deployment_receipts "
        "DROP CONSTRAINT ck_deployment_receipts_receiptstatus"
    )
    op.execute(
        "ALTER TABLE deployment_receipts "
        f"ADD CONSTRAINT ck_deployment_receipts_receiptstatus "
        f"{CONSTRAINT.format(values=STORED_DUPLICATE_REJECTED)}"
    )


def downgrade() -> None:
    # сужение проверки назад теряет данные: строки `rejected` перестают
    # проходить констрейнт, а удалить квитанции — потеря фактов приёма
    raise NotImplementedError(
        "сужение статусов квитанций требует удаления строк rejected"
    )
