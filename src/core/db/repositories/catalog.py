from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from src.core.db.models.observed_edge import ObservedEdge
from src.core.db.models.service_dependency import ServiceDependency
from src.core.db.models.service_health import ServiceHealth
from src.core.db.repositories.base import BaseRepository


class ServiceDependencyRepository(BaseRepository[ServiceDependency]):
    model = ServiceDependency

    async def list_for_service(
        self, project_id: UUID, service_id: UUID
    ) -> Sequence[ServiceDependency]:
        query = (
            select(ServiceDependency)
            .where(
                ServiceDependency.project_id == project_id,
                ServiceDependency.from_service_id == service_id,
            )
            .order_by(ServiceDependency.to_service_id, ServiceDependency.kind)
        )
        return (await self._session.scalars(query)).all()

    async def list_for_project(self, project_id: UUID) -> Sequence[ServiceDependency]:
        query = (
            select(ServiceDependency)
            .where(ServiceDependency.project_id == project_id)
            .order_by(ServiceDependency.from_service_id, ServiceDependency.to_service_id)
        )
        return (await self._session.scalars(query)).all()

    async def upsert(
        self, project_id: UUID, from_service_id: UUID, to_service_id: UUID, kind: str
    ) -> None:
        statement = (
            insert(ServiceDependency)
            .values(
                project_id=project_id,
                from_service_id=from_service_id,
                to_service_id=to_service_id,
                kind=kind,
            )
            .on_conflict_do_nothing(index_elements=["from_service_id", "to_service_id", "kind"])
        )
        await self._session.execute(statement)

    async def delete(self, from_service_id: UUID, to_service_id: UUID, kind: str | None) -> None:
        query = delete(ServiceDependency).where(
            ServiceDependency.from_service_id == from_service_id,
            ServiceDependency.to_service_id == to_service_id,
        )
        if kind is not None:
            query = query.where(ServiceDependency.kind == kind)
        await self._session.execute(query)


class TopologyRepository(BaseRepository[ObservedEdge]):
    model = ObservedEdge

    async def list_edges(self, project_id: UUID) -> Sequence[ObservedEdge]:
        query = (
            select(ObservedEdge)
            .where(ObservedEdge.project_id == project_id)
            .order_by(ObservedEdge.from_service_id, ObservedEdge.to_service_id)
        )
        return (await self._session.scalars(query)).all()

    async def upsert_edge(
        self,
        project_id: UUID,
        from_service_id: UUID,
        to_service_id: UUID,
        last_observed_at: datetime | None,
    ) -> None:
        statement = (
            insert(ObservedEdge)
            .values(
                project_id=project_id,
                from_service_id=from_service_id,
                to_service_id=to_service_id,
                evidence_source="traces",
                last_observed_at=last_observed_at,
            )
            .on_conflict_do_update(
                index_elements=["from_service_id", "to_service_id", "evidence_source"],
                set_={"last_observed_at": last_observed_at},
            )
        )
        await self._session.execute(statement)


class ServiceHealthRepository(BaseRepository[ServiceHealth]):
    model = ServiceHealth

    async def get(self, service_id: UUID) -> ServiceHealth | None:
        return await self._session.get(ServiceHealth, service_id)

    async def upsert(
        self,
        service_id: UUID,
        status: str,
        error_rate_pct: float | None,
        latency_p95_ms: float | None,
        updated_at: datetime,
        expires_at: datetime,
    ) -> None:
        statement = (
            insert(ServiceHealth)
            .values(
                service_id=service_id,
                status=status,
                error_rate_pct=error_rate_pct,
                latency_p95_ms=latency_p95_ms,
                updated_at=updated_at,
                expires_at=expires_at,
            )
            .on_conflict_do_update(
                index_elements=["service_id"],
                set_={
                    "status": status,
                    "error_rate_pct": error_rate_pct,
                    "latency_p95_ms": latency_p95_ms,
                    "updated_at": updated_at,
                    "expires_at": expires_at,
                },
                # опоздавшее наблюдение не перетирает более свежее
                where=ServiceHealth.updated_at <= updated_at,
            )
        )
        await self._session.execute(statement)
