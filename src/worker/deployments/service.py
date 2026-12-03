from datetime import UTC, datetime
from uuid import UUID

from aiip_kit.messaging.message import MessageV1

from src.core.access.acl import ACTIVE_LIFECYCLE_VERSION
from src.core.db.dto.deployment import DeploymentData
from src.core.db.enums import ReceiptStatus
from src.core.db.models.deployment_receipt import DeploymentReceipt
from src.core.db.uow import UnitOfWork


class DeploymentService:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def record(
        self, message: MessageV1, receipt_id: UUID, environment_id: UUID, deployment: DeploymentData
    ) -> None:
        if (
            message.project_id != deployment.project_id
            or environment_id != deployment.environment_id
        ):
            raise ValueError("Проект или окружение выкатки не совпадает с привязкой ingest")
        if (
            message.lifecycle_version is None
            or message.lifecycle_version > ACTIVE_LIFECYCLE_VERSION
        ):
            raise ValueError("Неизвестная версия жизненного цикла проекта")

        if not await self._uow.inbox.accept(message.type, message):
            return
        if (
            message.lifecycle_version < ACTIVE_LIFECYCLE_VERSION
            or (message.expires_at is not None and message.expires_at <= datetime.now(UTC))
            or await self._uow.deletions.get_by_id(deployment.project_id) is not None
        ):
            await self._uow.commit()
            return

        services = await self._uow.services.list_by_ids(
            deployment.project_id, deployment.environment_id, (deployment.service_id,)
        )
        if not services:
            await self._reject(receipt_id, deployment.project_id)
            raise ValueError("Сервис выкатки отсутствует в проекте и окружении")
        outcome = await self._uow.deployments.record(deployment)
        if outcome is None:
            await self._reject(receipt_id, deployment.project_id)
            raise ValueError("Ключ источника выкатки уже использован с другими данными")
        self._uow.receipts.add(
            DeploymentReceipt(
                receipt_id=receipt_id,
                project_id=deployment.project_id,
                status=ReceiptStatus(outcome),
            )
        )
        await self._uow.commit()

    async def _reject(self, receipt_id: UUID, project_id: UUID) -> None:
        """Постоянная ошибка обработки: квитанция `rejected` до отхода в dead letter.

        Источник уже получил `202` и `receipt_id`; без этой записи он читал бы
        `404` навсегда. Сообщение всё равно уходит в dead letter для разбора.
        """
        self._uow.receipts.add(
            DeploymentReceipt(
                receipt_id=receipt_id, project_id=project_id, status=ReceiptStatus.REJECTED
            )
        )
        await self._uow.commit()
