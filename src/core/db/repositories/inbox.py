from aiip_kit.messaging.message import MessageV1
from aiip_kit.outbox.inbox import InboxGuard
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.db.models import inbox


class InboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._guard = InboxGuard(inbox)

    async def accept(self, handler: str, message: MessageV1) -> bool:
        return await self._guard.accept(self._session, handler, message)
