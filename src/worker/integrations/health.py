from uuid import UUID

from src.core.db.uow import UnitOfWork
from src.worker.integrations.schemas import ServiceHealthChangedData


class ServiceHealthService:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def record(self, project_id: UUID, data: ServiceHealthChangedData) -> None:
        service = await self._uow.services.get_by_id(data.service_id)
        if service is None or service.project_id != project_id:
            return
        await self._uow.health.upsert(
            service.id,
            data.status,
            data.error_rate_pct,
            data.latency_p95_ms,
            updated_at=data.observed_at,
            expires_at=data.expires_at,
        )
        await self._uow.commit()
