from uuid import UUID

from aiip_kit.messaging.consumer import Binding, Consumer, QueueSpec
from aiip_kit.messaging.message import MessageV1
from aiip_kit.messaging.topology import commands_exchange
from aio_pika.abc import AbstractChannel
from dishka import AsyncContainer
from pydantic import BaseModel, ValidationError

from src.core.db.exc import DatabaseUnavailableError
from src.core.project_deletion import ProjectCleanup

CLEANUP_COMPLETED = "cleanup.completed"


class CleanupCompleted(BaseModel):
    project_id: UUID
    lifecycle_version: int
    participant: str


class ProjectCleanupConsumer:
    def __init__(self, container: AsyncContainer) -> None:
        self._container = container

    async def start(self, channel: AbstractChannel) -> None:
        specification = QueueSpec(
            name="projects.cleanup",
            bindings=[Binding(commands_exchange("projects"), "direct", CLEANUP_COMPLETED)],
            transient=(DatabaseUnavailableError,),
        )
        await Consumer(channel, specification, self.handle).start()

    async def handle(self, message: MessageV1, attempt: int) -> None:
        try:
            data = CleanupCompleted.model_validate(message.data)
        except ValidationError:
            raise ValueError("Некорректное подтверждение очистки") from None
        if (
            message.kind != "command"
            or message.type != CLEANUP_COMPLETED
            or message.producer != data.participant
            or message.project_id != data.project_id
            or message.lifecycle_version != data.lifecycle_version
        ):
            raise ValueError("Подтверждение очистки не совпадает с конвертом")
        async with self._container() as scope:
            cleanup = await scope.get(ProjectCleanup)
            await cleanup.accept(data.project_id, data.lifecycle_version, data.participant)
