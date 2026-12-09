from uuid import UUID

from aiip_kit.messaging.consumer import Binding, Consumer, QueueSpec
from aiip_kit.messaging.message import MessageV1
from aiip_kit.messaging.topology import events_exchange
from aio_pika.abc import AbstractChannel
from dishka import AsyncContainer
from pydantic import ValidationError

from src.core.config import cfg
from src.core.db.exc import DatabaseUnavailableError
from src.worker.integrations.health import ServiceHealthService
from src.worker.integrations.schemas import ServiceHealthChangedData, TopologyObservedData
from src.worker.integrations.topology import TopologyService

TOPOLOGY_OBSERVED = "topology.observed"
SERVICE_HEALTH_CHANGED = "service.health_changed"

SPEC = QueueSpec(
    name=f"{cfg.service.name}.integrations-events",
    bindings=[
        Binding(events_exchange("integrations"), "topic", TOPOLOGY_OBSERVED),
        Binding(events_exchange("integrations"), "topic", SERVICE_HEALTH_CHANGED),
    ],
    max_length=10_000,
    max_bytes=32 * 1024 * 1024,
    transient=(DatabaseUnavailableError,),
)


class IntegrationsConsumer:
    """События `integrations` о наблюдаемой топологии и здоровье сервисов."""

    def __init__(self, container: AsyncContainer) -> None:
        self._container = container

    async def start(self, channel: AbstractChannel) -> None:
        await Consumer(channel, SPEC, self.handle).start()

    async def handle(self, message: MessageV1, attempt: int) -> None:
        if message.kind != "event" or message.producer != "integrations":
            raise ValueError("Неизвестный тип или отправитель события")
        if message.project_id is None:
            raise ValueError(f"Событие {message.type} без project_id")
        if message.type == TOPOLOGY_OBSERVED:
            await self._handle_topology(message.project_id, message)
        elif message.type == SERVICE_HEALTH_CHANGED:
            await self._handle_health(message.project_id, message)
        else:
            raise ValueError("Неизвестный тип события")

    async def _handle_topology(self, project_id: UUID, message: MessageV1) -> None:
        try:
            data = TopologyObservedData.model_validate(message.data)
        except ValidationError:
            raise ValueError("Некорректные поля события topology.observed") from None
        async with self._container() as scope:
            service = await scope.get(TopologyService)
            await service.record(project_id, data)

    async def _handle_health(self, project_id: UUID, message: MessageV1) -> None:
        try:
            data = ServiceHealthChangedData.model_validate(message.data)
        except ValidationError:
            raise ValueError("Некорректные поля события service.health_changed") from None
        async with self._container() as scope:
            service = await scope.get(ServiceHealthService)
            await service.record(project_id, data)
