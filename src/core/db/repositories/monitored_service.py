from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select

from src.core.db.models.monitored_service import MonitoredService
from src.core.db.repositories.base import BaseRepository


class MonitoredServiceRepository(BaseRepository[MonitoredService]):
    model = MonitoredService

    async def has_services(self, environment_id: UUID) -> bool:
        query = (
            select(MonitoredService.id)
            .where(MonitoredService.environment_id == environment_id)
            .limit(1)
        )
        return (await self._session.scalar(query)) is not None

    async def delete(self, service: MonitoredService) -> None:
        await self._session.delete(service)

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
