from aiip_kit.messaging.message import MessageV1
from aiip_kit.messaging.topology import Destination
from aiip_kit.outbox.writer import OutboxWriter
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.db.models import outbox


class OutboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._writer = OutboxWriter(outbox)

    async def add(self, message: MessageV1, destination: Destination | None = None) -> None:
        await self._writer.add(
            self._session, message, destination or Destination.event(message.producer, message.type)
        )
