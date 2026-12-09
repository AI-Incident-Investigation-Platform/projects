from collections.abc import AsyncIterator

from aiip_kit.messaging.publisher import AmqpPublisher
from aiip_kit.outbox.relay import OutboxRelay, RelaySettings
from dishka import Provider, Scope, provide
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.config import cfg
from src.core.db.models import outbox
from src.core.email.service import EmailService
from src.core.rabbitmq.client import RabbitmqClient


class RabbitmqProvider(Provider):
    email_service = provide(EmailService, scope=Scope.APP)

    @provide(scope=Scope.APP)
    async def get_client(self) -> AsyncIterator[RabbitmqClient]:
        client = RabbitmqClient()
        yield client
        await client.close()

    @provide(scope=Scope.APP)
    async def get_event_relay(
        self, session_factory: async_sessionmaker
    ) -> AsyncIterator[OutboxRelay]:
        publisher = AmqpPublisher(
            cfg.rabbitmq.url,
            connect_timeout=cfg.rabbitmq.connect_timeout_seconds,
            publish_timeout=cfg.rabbitmq.publish_timeout_seconds,
        )
        try:
            yield OutboxRelay(session_factory, outbox, publisher, RelaySettings(batch_size=1))
        finally:
            await publisher.close()
