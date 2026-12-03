from uuid import UUID

from src.core.db.models.deployment_receipt import DeploymentReceipt
from src.core.db.repositories.base import BaseRepository


class DeploymentReceiptRepository(BaseRepository[DeploymentReceipt]):
    model = DeploymentReceipt

    def add(self, receipt: DeploymentReceipt) -> None:
        self._session.add(receipt)

    async def get(self, receipt_id: UUID) -> DeploymentReceipt | None:
        return await self._session.get(DeploymentReceipt, receipt_id)
