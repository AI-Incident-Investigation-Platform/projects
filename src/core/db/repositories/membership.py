from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import joinedload, selectinload

from src.core.db.dto.member import MemberDTO
from src.core.db.dto.role import RoleDTO
from src.core.db.models.membership import Membership
from src.core.db.models.role import Role
from src.core.db.repositories.base import BaseRepository


class MembershipRepository(BaseRepository[Membership]):
    model = Membership

    async def get_permissions(self, project_id: UUID, user_id: UUID) -> frozenset[str] | None:
        """Права участника в проекте; не участник — None."""
        permissions = await self._session.scalar(
            select(Role.permissions)
            .join(Membership, Membership.role_id == Role.id)
            .where(Membership.project_id == project_id, Membership.user_id == user_id)
        )
        return None if permissions is None else frozenset(permissions)

    async def lock_pair(
        self, project_id: UUID, actor_id: UUID, target_id: UUID
    ) -> dict[UUID, Membership]:
        # После ожидания FOR UPDATE роль могла смениться. Читаем роли по новым
        # role_id отдельным SELECT, встречные операции берут строки в одном порядке.
        query = (
            select(Membership)
            .options(selectinload(Membership.role))
            .where(
                Membership.project_id == project_id, Membership.user_id.in_([actor_id, target_id])
            )
            .order_by(Membership.user_id)
            .with_for_update(of=Membership)
        )
        return {row.user_id: row for row in await self._session.scalars(query)}

    async def get(self, project_id: UUID, user_id: UUID) -> Membership | None:
        query = (
            select(Membership)
            .options(joinedload(Membership.role))
            .where(Membership.project_id == project_id, Membership.user_id == user_id)
        )
        return await self._session.scalar(query)

    async def list_for_project(self, project_id: UUID) -> tuple[MemberDTO, ...]:
        # Один набор прав на роль. Одинаковый порядок связывает даты с участниками.
        members = Membership.__table__.c
        roles = Role.__table__.c
        query = (
            select(
                roles.id,
                roles.key,
                roles.name,
                roles.permissions,
                func.array_agg(aggregate_order_by(members.user_id, members.user_id)),
                func.array_agg(aggregate_order_by(members.created_at, members.user_id)),
            )
            .join(Membership.__table__, members.role_id == roles.id)
            .where(members.project_id == project_id)
            .group_by(roles.id)
        )
        result: list[MemberDTO] = []
        for role_id, key, name, permissions, users, dates in await self._session.execute(query):
            role = RoleDTO(role_id, key, name, tuple(permissions))
            result.extend(
                MemberDTO(project_id, user_id, role, joined_at)
                for user_id, joined_at in zip(users, dates, strict=True)
            )
        result.sort(key=lambda member: (member.joined_at, member.user_id))
        return tuple(result)

    async def lock_holders(self, project_id: UUID, permission: str) -> Sequence[UUID]:
        """Участники с правом под блокировкой: параллельное снятие не оставит проект без них."""
        query = (
            select(Membership.user_id)
            .join(Role, Role.id == Membership.role_id)
            .where(Membership.project_id == project_id, Role.permissions.contains([permission]))
            .order_by(Membership.user_id)
            .with_for_update(of=Membership)
        )
        return (await self._session.scalars(query)).all()

    async def delete(self, membership: Membership) -> None:
        await self._session.delete(membership)
