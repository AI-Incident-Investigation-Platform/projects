from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, delete, or_, select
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

    async def upsert_edges(
        self, project_id: UUID, edges: dict[tuple[UUID, UUID], datetime | None]
    ) -> None:
        if not edges:
            return
        statement = insert(ObservedEdge).values(
            [
                {
                    "project_id": project_id,
                    "from_service_id": source,
                    "to_service_id": target,
                    "evidence_source": "traces",
                    "last_observed_at": observed,
                }
                for (source, target), observed in sorted(edges.items())
            ]
        )
        observed_at = statement.excluded.last_observed_at
        statement = statement.on_conflict_do_update(
            index_elements=["from_service_id", "to_service_id", "evidence_source"],
            set_={"last_observed_at": observed_at},
            where=and_(
                observed_at.is_not(None),
                or_(
                    ObservedEdge.last_observed_at.is_(None),
                    ObservedEdge.last_observed_at < observed_at,
                ),
            ),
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
                # При равном времени принимаем уточнения, пропускаем точный повтор.
                where=and_(
                    ServiceHealth.updated_at <= updated_at,
                    or_(
                        ServiceHealth.updated_at < updated_at,
                        ServiceHealth.status != status,
                        ServiceHealth.error_rate_pct.is_distinct_from(error_rate_pct),
                        ServiceHealth.latency_p95_ms.is_distinct_from(latency_p95_ms),
                        ServiceHealth.expires_at != expires_at,
                    ),
                ),
            )
        )
        await self._session.execute(statement)
