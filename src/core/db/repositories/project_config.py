from uuid import UUID

from sqlalchemy import select

from src.core.db.models.project_config_snapshot import ProjectConfigSnapshot
from src.core.db.repositories.base import BaseRepository


class ProjectConfigRepository(BaseRepository[ProjectConfigSnapshot]):
    model = ProjectConfigSnapshot

    async def latest(self, project_id: UUID) -> ProjectConfigSnapshot | None:
        return await self._session.scalar(
            select(ProjectConfigSnapshot)
            .where(ProjectConfigSnapshot.project_id == project_id)
            .order_by(ProjectConfigSnapshot.version.desc())
            .limit(1)
        )
