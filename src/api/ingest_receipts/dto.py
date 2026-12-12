from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from src.core.db.enums import ReceiptStatus


@dataclass(frozen=True)
class Receipt:
    receipt_id: UUID
    project_id: UUID
    status: ReceiptStatus
    created_at: datetime
