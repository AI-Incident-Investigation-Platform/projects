from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, select

from src.core.db.models.project_deletion import ProjectDeletion
from src.core.db.repositories.base import BaseRepository


class ProjectDeletionRepository(BaseRepository[ProjectDeletion]):
    model = ProjectDeletion

    async def get_for_update(self, project_id: UUID) -> ProjectDeletion | None:
        return await self._session.get(ProjectDeletion, project_id, with_for_update=True)

    async def claim_retry(self, now: datetime) -> ProjectDeletion | None:
        return await self._session.scalar(
            select(ProjectDeletion)
            .where(ProjectDeletion.finished_at.is_(None), ProjectDeletion.next_attempt_at <= now)
            .order_by(ProjectDeletion.next_attempt_at, ProjectDeletion.project_id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )

    async def forget_completed_before(self, cutoff: datetime) -> None:
        await self._session.execute(
            delete(ProjectDeletion).where(ProjectDeletion.finished_at <= cutoff)
        )

    async def deadlines(self) -> tuple[datetime | None, datetime | None]:
        deletion = ProjectDeletion
        retry, finished = (
            await self._session.execute(
                select(
                    func.min(deletion.next_attempt_at).filter(deletion.finished_at.is_(None)),
                    func.min(deletion.finished_at),
                )
            )
        ).one()
        return retry, finished
