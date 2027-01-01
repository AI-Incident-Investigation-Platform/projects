import asyncio
import contextlib
import logging

import aio_pika
from aiip_kit.outbox.schedule import run_scheduled
from aio_pika.abc import AbstractRobustConnection
from aio_pika.exceptions import AMQPError
from dishka import AsyncContainer

from src.core.config import cfg
from src.core.project_deletion import ProjectCleanup
from src.worker.deployments.consumer import DeploymentConsumer
from src.worker.integrations.consumer import IntegrationsConsumer
from src.worker.project_cleanup.consumer import ProjectCleanupConsumer
from src.worker.token_usage.consumer import TokenUsageConsumer

log = logging.getLogger(__name__)

RECONNECT_DELAY_SECONDS = 5


async def run_consumers(container: AsyncContainer, stop: asyncio.Event) -> None:
    """Консьюмеры процесса: подключается к брокеру, пока не выйдет; дальше переподключается сам.

    Недоступный при старте брокер не мешает HTTP: попытки повторяются в фоне.
    """
    connection: AbstractRobustConnection | None = None
    while connection is None and not stop.is_set():
        try:
            connection = await aio_pika.connect_robust(
                cfg.rabbitmq.url, timeout=cfg.rabbitmq.connect_timeout_seconds
            )
            channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
            await TokenUsageConsumer(container).start(channel)
            await DeploymentConsumer(container).start(channel)
            await IntegrationsConsumer(container).start(channel)
            await ProjectCleanupConsumer(container).start(channel)
        except AMQPError, OSError, TimeoutError:
            if connection is not None:
                await connection.close()
                connection = None
            log.warning(
                "Брокер недоступен, консьюмеры не запущены",
                extra={"event": "consumer.connect_failed"},
            )
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), RECONNECT_DELAY_SECONDS)
    await stop.wait()
    if connection is not None:
        await connection.close()


async def run_cleanup_maintenance(
    container: AsyncContainer, stop: asyncio.Event, wake: asyncio.Event
) -> None:
    busy_delay = 0.0

    async def process() -> float | None:
        nonlocal busy_delay
        async with container() as scope:
            delay = await (await scope.get(ProjectCleanup)).maintain()
        if delay == "busy":
            # SKIP LOCKED пропустил строки, а rollback не пришлёт уведомление.
            busy_delay = min(0.1, busy_delay * 2) if busy_delay else 0.01
            return busy_delay
        busy_delay = 0.0
        return delay

    await run_scheduled(stop, wake, process)
