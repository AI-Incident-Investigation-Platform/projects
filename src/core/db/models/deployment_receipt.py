from datetime import datetime
from uuid import UUID

from sqlalchemy import ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from src.core.db.enums import ReceiptStatus
from src.core.db.models.base import Base


class DeploymentReceipt(Base):
    """Квитанция приёма выкатки: что стало с фактом после обработки."""

    __tablename__ = "deployment_receipts"

    receipt_id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[ReceiptStatus]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
