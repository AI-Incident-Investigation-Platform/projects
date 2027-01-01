from uuid import UUID

from src.core.db.uow import UnitOfWork
from src.worker.integrations.schemas import TopologyObservedData


class TopologyService:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    async def record(self, project_id: UUID, data: TopologyObservedData) -> None:
        services = await self.uow.services.topology_ids(project_id, 1000)
        # При дубле пары в одном сообщении побеждает последняя запись.
        edges = {
            (edge.from_service_id, edge.to_service_id): edge.last_observed_at
            for edge in data.edges
            if edge.from_service_id in services
            and edge.to_service_id in services
            and edge.from_service_id != edge.to_service_id
        }
        await self.uow.topology.upsert_edges(project_id, edges)
        await self.uow.commit()
