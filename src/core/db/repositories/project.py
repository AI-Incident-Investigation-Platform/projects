from uuid import UUID

from sqlalchemy import ColumnElement, func, select, true, update

from src.core.db.dto.acl import AclEntryDTO, RecipientsDTO
from src.core.db.dto.project import ProjectDTO
from src.core.db.enums import InvitationStatus
from src.core.db.models.invitation import Invitation
from src.core.db.models.membership import Membership
from src.core.db.models.project import Project
from src.core.db.models.project_deletion import ProjectDeletion
from src.core.db.models.role import Role
from src.core.db.repositories.base import BaseRepository


class ProjectRepository(BaseRepository[Project]):
    model = Project

    async def recipients(self, project_id: UUID) -> RecipientsDTO:
        query = (
            select(Project.acl_version, func.array_agg(Membership.user_id))
            .join(Membership, Membership.project_id == Project.id)
            .where(
                Project.id == project_id,
                ~select(ProjectDeletion.project_id)
                .where(ProjectDeletion.project_id == Project.id)
                .exists(),
            )
            .group_by(Project.id)
        )
        row = (await self._session.execute(query)).one_or_none()
        return RecipientsDTO(0, ()) if row is None else RecipientsDTO(row[0], tuple(row[1]))

    async def get(self, project_id: UUID) -> Project | None:
        return await self._session.get(Project, project_id)

    async def get_for_update(self, project_id: UUID) -> Project | None:
        return await self._session.get(Project, project_id, with_for_update=True)

    async def get_for_key_share(self, project_id: UUID) -> Project | None:
        return await self._session.get(
            Project, project_id, with_for_update={"read": True, "key_share": True}
        )

    async def get_for_member(self, project_id: UUID, user_id: UUID) -> Project | None:
        query = select(Project).where(
            Project.id == project_id, self._active(), self._member(user_id)
        )
        return await self._session.scalar(query)

    async def get_avatar_id(self, project_id: UUID, user_id: UUID) -> UUID | None:
        invited = (
            select(Invitation.id)
            .where(
                Invitation.project_id == Project.id,
                Invitation.user_id == user_id,
                Invitation.status == InvitationStatus.PENDING,
                Invitation.expires_at > func.statement_timestamp(),
            )
            .exists()
        )
        query = select(Project.avatar_id).where(
            Project.id == project_id, self._active(), self._member(user_id) | invited
        )
        return await self._session.scalar(query)

    @staticmethod
    def _active() -> ColumnElement[bool]:
        return (
            ~select(ProjectDeletion.project_id)
            .where(ProjectDeletion.project_id == Project.id)
            .exists()
        )

    @staticmethod
    def _member(user_id: UUID) -> ColumnElement[bool]:
        return (
            select(Membership.project_id)
            .where(Membership.project_id == Project.id, Membership.user_id == user_id)
            .exists()
        )

    async def remove(self, project: Project) -> None:
        await self._session.delete(project)

    async def list_for_member(
        self, user_id: UUID, page: int, per_page: int
    ) -> tuple[tuple[ProjectDTO, ...], int]:
        memberships = Membership.__table__.c
        deleted = ProjectDeletion.__table__.c
        projects = Project.__table__.c
        visible = (
            select(memberships.project_id)
            .outerjoin(ProjectDeletion.__table__, deleted.project_id == memberships.project_id)
            .where(memberships.user_id == user_id, deleted.project_id.is_(None))
            .cte("visible")
        )
        total = select(func.count().label("total")).select_from(visible).subquery()
        window = (
            select(visible.c.project_id)
            .order_by(visible.c.project_id)
            .offset((page - 1) * per_page)
            .limit(per_page)
            .subquery()
        )
        query = (
            select(
                total.c.total,
                projects.id,
                projects.slug,
                projects.name,
                projects.description,
                projects.created_at,
                projects.avatar_id,
            )
            .select_from(total)
            .outerjoin(window, true())
            .outerjoin(Project.__table__, projects.id == window.c.project_id)
            .order_by(projects.id)
        )
        rows = (await self._session.execute(query)).all()
        return tuple(ProjectDTO(*row[1:]) for row in rows if row.id is not None), rows[0].total

    async def bump_acl_version(self, project_id: UUID) -> int:
        """Отмечает изменение доступа; строка проекта остаётся заблокированной до commit.

        Блокировка выстраивает изменения доступа одного проекта в очередь, и версия
        в Dragonfly растёт в том же порядке, что и commit'ы.
        """
        result = await self._session.execute(
            update(Project)
            .where(Project.id == project_id)
            # изменение участников не меняет сам проект: updated_at остаётся прежним
            .values(acl_version=Project.acl_version + 1, updated_at=Project.updated_at)
            .returning(Project.acl_version)
        )
        return result.scalar_one()

    async def get_acl(self, project_id: UUID, user_id: UUID) -> AclEntryDTO | None:
        """Доступ пользователя к проекту; проекта нет — None."""
        query = (
            select(
                Project.acl_version,
                Role.key,
                Role.version,
                Role.permissions,
                ProjectDeletion.lifecycle_version,
            )
            .select_from(Project)
            .outerjoin(
                Membership,
                (Membership.project_id == Project.id) & (Membership.user_id == user_id),
            )
            .outerjoin(Role, Role.id == Membership.role_id)
            .outerjoin(ProjectDeletion, ProjectDeletion.project_id == Project.id)
            .where(Project.id == project_id)
        )
        row = (await self._session.execute(query)).one_or_none()
        if row is None:
            return None
        acl_version, role_key, role_version, permissions, deletion_version = row
        return AclEntryDTO(
            acl_version=acl_version,
            role_key=role_key,
            role_version=role_version,
            permissions=tuple(permissions or ()),
            deletion_version=deletion_version,
        )
