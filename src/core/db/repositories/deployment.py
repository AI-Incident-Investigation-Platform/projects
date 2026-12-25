import json
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from src.core.db.dto.deployment import DeploymentData
from src.core.db.models.deployment import Deployment
from src.core.db.repositories.base import BaseRepository


class DeploymentRepository(BaseRepository[Deployment]):
    model = Deployment

    async def has_for_service(self, service_id: UUID) -> bool:
        query = select(Deployment.id).where(Deployment.service_id == service_id).limit(1)
        return await self._session.scalar(query) is not None

    async def record(self, deployment: DeploymentData) -> Literal["stored", "duplicate"] | None:
        """Сохраняет факт: `stored` новый, `duplicate` повтор, `None` ключ занят другими данными."""
        source_key = sha256(
            json.dumps([deployment.source, deployment.source_event_id]).encode()
        ).hexdigest()
        result = await self._session.execute(
            insert(Deployment)
            .values(**asdict(deployment), source_key=source_key)
            .on_conflict_do_nothing(index_elements=[Deployment.project_id, Deployment.source_key])
            .returning(Deployment.id)
        )
        if result.first() is not None:
            return "stored"
        stored = await self._session.scalar(
            select(Deployment).where(
                Deployment.project_id == deployment.project_id,
                Deployment.source_key == source_key,
            )
        )
        if stored is None or DeploymentData.from_orm(stored) != deployment:
            return None
        return "duplicate"

    async def list_for_project(
        self,
        project_id: UUID,
        environment_id: UUID | None,
        service_id: UUID | None,
        page: int,
        per_page: int,
    ) -> tuple[Sequence[Deployment], int]:
        """Страница выкаток проекта: по времени выкатки, свежие сверху."""
        filters = [Deployment.project_id == project_id]
        if environment_id is not None:
            filters.append(Deployment.environment_id == environment_id)
        if service_id is not None:
            filters.append(Deployment.service_id == service_id)
        total = await self._session.scalar(select(func.count(Deployment.id)).where(*filters))
        query = (
            select(Deployment)
            .where(*filters)
            .order_by(Deployment.deployed_at.desc(), Deployment.id.desc())
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
        return (await self._session.scalars(query)).all(), total or 0

    async def list_for_investigation(
        self,
        project_id: UUID,
        environment_id: UUID,
        service_ids: tuple[UUID, ...],
        time_from: datetime,
        time_to: datetime,
    ) -> Sequence[Deployment]:
        query = (
            select(Deployment)
            .where(
                Deployment.project_id == project_id,
                Deployment.environment_id == environment_id,
                Deployment.service_id.in_(service_ids),
                Deployment.deployed_at.between(time_from, time_to),
            )
            .order_by(Deployment.deployed_at, Deployment.id)
        )
        return (await self._session.scalars(query)).all()
