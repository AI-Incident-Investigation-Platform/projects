from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select

from src.core.db.models.environment import Environment
from src.core.db.repositories.base import BaseRepository


class EnvironmentRepository(BaseRepository[Environment]):
    model = Environment

    async def list_for_project(
        self, project_id: UUID, page: int, per_page: int
    ) -> tuple[Sequence[Environment], int]:
        total = await self._session.scalar(
            select(func.count(Environment.id)).where(Environment.project_id == project_id)
        )
        query = (
            select(Environment)
            .where(Environment.project_id == project_id)
            .order_by(Environment.id)
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
        return (await self._session.scalars(query)).all(), total or 0

    async def delete(self, environment: Environment) -> None:
        await self._session.delete(environment)
