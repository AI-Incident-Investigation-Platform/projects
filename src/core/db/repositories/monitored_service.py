from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, func, select

from src.core.db.models.environment import Environment
from src.core.db.models.monitored_service import MonitoredService
from src.core.db.models.service_health import ServiceHealth
from src.core.db.repositories.base import BaseRepository


class MonitoredServiceRepository(BaseRepository[MonitoredService]):
    model = MonitoredService

    async def contains_all(self, project_id: UUID, ids: list[UUID]) -> bool:
        rows = await self._session.scalars(
            select(MonitoredService.id).where(
                MonitoredService.project_id == project_id, MonitoredService.id.in_(ids)
            )
        )
        return set(rows) == set(ids)

    async def alert_services(
        self,
        project_id: UUID,
        environment_id: UUID,
        service_ids: tuple[UUID, ...],
        external_name: str | None,
    ) -> list[MonitoredService] | None:
        # LEFT JOIN отличает пустое окружение от удалённого. Для неоднозначного
        # имени достаточно увидеть два сервиса, ни один из них не выбираем.
        match = (
            MonitoredService.external_names.contains([external_name])
            if external_name
            else MonitoredService.id.in_(service_ids)
        )
        query = (
            select(MonitoredService)
            .select_from(Environment)
            .outerjoin(
                MonitoredService,
                and_(
                    MonitoredService.environment_id == Environment.id,
                    MonitoredService.project_id == Environment.project_id,
                    match,
                ),
            )
            .where(Environment.id == environment_id, Environment.project_id == project_id)
        )
        if external_name:
            query = query.limit(2)
        rows = (await self._session.scalars(query)).all()
        if not rows:
            return None
        return [row for row in rows if row is not None]

    async def has_services(self, environment_id: UUID) -> bool:
        query = (
            select(MonitoredService.id)
            .where(MonitoredService.environment_id == environment_id)
            .limit(1)
        )
        return (await self._session.scalar(query)) is not None

    async def get_for_update(self, service_id: UUID) -> MonitoredService | None:
        return await self._session.get(
            MonitoredService, service_id, with_for_update=True, populate_existing=True
        )

    async def delete(self, service: MonitoredService) -> None:
        await self._session.delete(service)

    async def topology_health(
        self, project_id: UUID, environment_id: UUID, limit: int
    ) -> Sequence[tuple[UUID, ServiceHealth | None]]:
        query = (
            select(MonitoredService.id, ServiceHealth)
            .outerjoin(ServiceHealth, ServiceHealth.service_id == MonitoredService.id)
            .where(
                MonitoredService.project_id == project_id,
                MonitoredService.environment_id == environment_id,
            )
            .order_by(MonitoredService.id)
            .limit(limit)
        )
        return (await self._session.execute(query)).tuples().all()

    async def health_counts(
        self, project_id: UUID, environment_id: UUID | None, now: datetime
    ) -> tuple[int, int]:
        healthy = func.count().filter(
            ServiceHealth.status == "healthy", ServiceHealth.expires_at > now
        )
        query = (
            select(healthy, func.count())
            .select_from(MonitoredService)
            .outerjoin(ServiceHealth, ServiceHealth.service_id == MonitoredService.id)
            .where(MonitoredService.project_id == project_id)
        )
        if environment_id is not None:
            query = query.where(MonitoredService.environment_id == environment_id)
        return (await self._session.execute(query)).tuples().one()

    async def catalog_entries(self, project_id: UUID) -> list[tuple[UUID, list[str]]]:
        rows = await self._session.execute(
            select(MonitoredService.id, MonitoredService.external_names)
            .where(MonitoredService.project_id == project_id)
            .order_by(MonitoredService.id)
        )
        return [(service_id, names) for service_id, names in rows.tuples()]

    async def list_all(
        self, project_id: UUID, environment_id: UUID | None, limit: int
    ) -> Sequence[MonitoredService]:
        """Все сервисы проекта или окружения для read-моделей; ограничены лимитом."""
        query = (
            select(MonitoredService)
            .where(MonitoredService.project_id == project_id)
            .order_by(MonitoredService.id)
            .limit(limit)
        )
        if environment_id is not None:
            query = query.where(MonitoredService.environment_id == environment_id)
        return (await self._session.scalars(query)).all()

    async def list_by_ids(
        self, project_id: UUID, environment_id: UUID, service_ids: tuple[UUID, ...]
    ) -> Sequence[MonitoredService]:
        query = (
            select(MonitoredService)
            .where(
                MonitoredService.project_id == project_id,
                MonitoredService.environment_id == environment_id,
                MonitoredService.id.in_(service_ids),
            )
            .order_by(MonitoredService.id)
        )
        return (await self._session.scalars(query)).all()

    async def list_for_project(
        self,
        project_id: UUID,
        environment_id: UUID | None,
        page: int,
        per_page: int,
    ) -> tuple[Sequence[MonitoredService], int]:
        filters = [MonitoredService.project_id == project_id]
        if environment_id is not None:
            filters.append(MonitoredService.environment_id == environment_id)
        total = await self._session.scalar(select(func.count(MonitoredService.id)).where(*filters))
        query = (
            select(MonitoredService)
            .where(*filters)
            .order_by(MonitoredService.id)
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
        return (await self._session.scalars(query)).all(), total or 0
