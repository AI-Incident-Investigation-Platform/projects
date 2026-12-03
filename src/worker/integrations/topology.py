from uuid import UUID

from src.core.db.uow import UnitOfWork
from src.worker.integrations.schemas import TopologyObservedData


class TopologyService:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def record(self, project_id: UUID, data: TopologyObservedData) -> None:
        services = {
            service.id for service in await self._uow.services.list_all(project_id, None, 1000)
        }
        for edge in data.edges:
            if edge.from_service_id not in services or edge.to_service_id not in services:
                continue
            if edge.from_service_id == edge.to_service_id:
                continue
            await self._uow.topology.upsert_edge(
                project_id, edge.from_service_id, edge.to_service_id, edge.last_observed_at
            )
        await self._uow.commit()
