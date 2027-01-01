from src.core.db.uow import UnitOfWork
from src.worker.token_usage.schemas import TokenUsedData


class TokenUsageService:
    """Отметка использования API-токенов, которую присылает ingest."""

    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    async def record(self, data: TokenUsedData) -> None:
        """Сдвигает `last_used_at` вперёд; повторная доставка пачки ничего не меняет.

        Идемпотентность — в самой операции (`greatest`), поэтому inbox по
        `message_id` не нужен. Неизвестный или удалённый токен пропускается.
        """
        await self.uow.api_tokens.mark_used(
            [(item.token_id, item.last_used_at) for item in data.items]
        )
        await self.uow.commit()
