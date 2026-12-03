from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel


class ReceiptResponse(BaseModel):
    receipt_id: UUID
    project_id: UUID
    status: Literal["stored", "duplicate", "rejected"]
    created_at: AwareDatetime
