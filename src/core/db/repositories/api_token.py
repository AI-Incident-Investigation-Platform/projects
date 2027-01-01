from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, text

from src.core.db.models.api_token import ApiToken
from src.core.db.repositories.base import BaseRepository


class ApiTokenRepository(BaseRepository[ApiToken]):
    model = ApiToken

    async def hashes_for_environment(self, environment_id: UUID) -> Sequence[str]:
        query = select(ApiToken.token_hash).where(ApiToken.environment_id == environment_id)
        return (await self._session.scalars(query)).all()

    async def list_for_project(
        self, project_id: UUID, page: int, per_page: int
    ) -> tuple[Sequence[ApiToken], int]:
        total = await self._session.scalar(
            select(func.count(ApiToken.id)).where(ApiToken.project_id == project_id)
        )
        query = (
            select(ApiToken)
            .where(ApiToken.project_id == project_id)
            .order_by(ApiToken.id)
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
        return (await self._session.scalars(query)).all(), total or 0

    async def get_in_project(self, project_id: UUID, token_id: UUID) -> ApiToken | None:
        return await self._session.scalar(
            select(ApiToken)
            .where(ApiToken.project_id == project_id, ApiToken.id == token_id)
            .with_for_update()
        )

    async def get_by_hash(self, token_hash: str) -> ApiToken | None:
        return await self._session.scalar(select(ApiToken).where(ApiToken.token_hash == token_hash))

    async def mark_used(self, items: Sequence[tuple[UUID, datetime]]) -> None:
        """Блокируем в порядке UUID, как при последовательном обновлении токенов."""
        if not items:
            return
        ids, times = zip(*items, strict=True)
        statement = text("""
            WITH usage AS (
                SELECT id, max(used_at) AS used_at
                FROM unnest(CAST(:ids AS uuid[]), CAST(:times AS timestamptz[])) AS u(id, used_at)
                GROUP BY id
            ), locked AS (
                SELECT t.id, u.used_at
                FROM api_tokens t JOIN usage u ON t.id = u.id
                WHERE t.last_used_at IS NULL OR t.last_used_at < u.used_at
                ORDER BY t.id FOR NO KEY UPDATE OF t
            )
            UPDATE api_tokens t SET last_used_at = greatest(t.last_used_at, l.used_at)
            FROM locked l WHERE t.id = l.id
        """)
        await self._session.execute(statement, {"ids": ids, "times": times})
