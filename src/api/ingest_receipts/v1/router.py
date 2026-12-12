from typing import Annotated
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Header, Response

from src.api.ingest_receipts.service import ReceiptService
from src.api.ingest_receipts.v1.schemas import ReceiptResponse

router = APIRouter(tags=["internal"], route_class=DishkaRoute)


@router.get("/ingest/receipts/{receipt_id}")
async def get_receipt(
    receipt_id: UUID,
    response: Response,
    service: FromDishka[ReceiptService],
    authorization: Annotated[str | None, Header()] = None,
) -> ReceiptResponse:
    receipt = await service.get(authorization, receipt_id)
    response.headers["Cache-Control"] = "no-store"
    return ReceiptResponse.model_validate(receipt, from_attributes=True)
