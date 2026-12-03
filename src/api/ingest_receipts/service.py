from uuid import UUID

from aiip_kit import errors as kit
from aiip_kit.service_auth.verifier import ServiceTokenVerifier

from src.api.exc.ingest_receipts import ReceiptNotFoundError
from src.api.ingest_receipts.v1.schemas import ReceiptResponse
from src.core.db.uow import UnitOfWork
from src.core.security.exc import NotAuthenticatedError, ServiceScopeDeniedError


class ReceiptService:
    def __init__(self, verifier: ServiceTokenVerifier, uow: UnitOfWork) -> None:
        self._verifier = verifier
        self._uow = uow

    async def get(self, authorization: str | None, receipt_id: UUID) -> ReceiptResponse:
        scope = "projects.receipts.read"
        try:
            await self._verifier.verify(authorization, scope)
        except kit.NotAuthenticatedError as exc:
            raise NotAuthenticatedError({"reason": "service_token"}) from exc
        except kit.PermissionDeniedError as exc:
            raise ServiceScopeDeniedError({"scope": scope}) from exc
        receipt = await self._uow.receipts.get(receipt_id)
        if receipt is None:
            raise ReceiptNotFoundError({"receipt_id": str(receipt_id)})
        return ReceiptResponse(
            receipt_id=receipt.receipt_id,
            project_id=receipt.project_id,
            status=receipt.status.value,
            created_at=receipt.created_at,
        )
