from aiip_kit.messaging.consumer import Binding, Consumer, QueueSpec
from aiip_kit.messaging.message import MessageV1
from aiip_kit.messaging.topology import commands_exchange
from aio_pika.abc import AbstractChannel
from dishka import AsyncContainer
from pydantic import ValidationError

from src.core.config import cfg
from src.core.db.dto.deployment import DeploymentData
from src.core.db.exc import DatabaseUnavailableError
from src.worker.deployments.schemas import DeploymentReceivedData
from src.worker.deployments.service import DeploymentService

DEPLOYMENT_RECEIVED = "deployment.received"

SPEC = QueueSpec(
    name=f"{cfg.service.name}.deployments",
    bindings=[Binding(commands_exchange(cfg.service.name), "direct", DEPLOYMENT_RECEIVED)],
    max_length=1000,
    max_bytes=16 * 1024 * 1024,
    transient=(DatabaseUnavailableError,),
)


class DeploymentConsumer:
    def __init__(self, container: AsyncContainer) -> None:
        self._container = container

    async def start(self, channel: AbstractChannel) -> None:
        await Consumer(channel, SPEC, self.handle).start()

    async def handle(self, message: MessageV1, attempt: int) -> None:
        if (
            message.kind != "command"
            or message.type != DEPLOYMENT_RECEIVED
            or message.producer != "ingest"
        ):
            raise ValueError("Неизвестный тип или отправитель команды")
        try:
            data = DeploymentReceivedData.model_validate(message.data)
        except ValidationError:
            raise ValueError("Некорректные поля команды deployment.received") from None
        deployment = DeploymentData.from_orm(data.payload)
        async with self._container() as scope:
            service = await scope.get(DeploymentService)
            await service.record(message, data.receipt_id, data.environment_id, deployment)
