import logging
from uuid import UUID, uuid7

from src.api.exc.projects import AvatarTooLargeError, ProjectSlugTakenError
from src.api.projects.dto import ProjectChanges, ProjectInput
from src.core.access.exc import PermissionDeniedError, ProjectNotFoundError
from src.core.access.service import ProjectAccess
from src.core.config import cfg
from src.core.db.avatar_guard import AvatarGuard
from src.core.db.dto.project import ProjectDTO
from src.core.db.enums import BuiltinRole, Permission
from src.core.db.exc import IntegrityViolationError
from src.core.db.models.membership import Membership
from src.core.db.models.project import Project
from src.core.db.pagination import Page, calc_pages
from src.core.db.uow import UnitOfWork
from src.core.errors import IntegrationError, PersistenceError
from src.core.project_events import ProjectEvents
from src.core.s3.dto import StoredObject
from src.core.s3.service import S3Service
from src.core.security.dto import CurrentUser

log = logging.getLogger(__name__)


class ProjectService:
    def __init__(
        self, uow: UnitOfWork, access: ProjectAccess, s3: S3Service, guard: AvatarGuard
    ) -> None:
        self.uow = uow
        self._access = access
        self._s3 = s3
        self._guard = guard

    async def list_projects(
        self, current_user: CurrentUser, page: int, per_page: int
    ) -> Page[ProjectDTO]:
        items, total = await self.uow.projects.list_for_member(current_user.user_id, page, per_page)
        return Page(items, page, per_page, total, calc_pages(total, per_page))

    async def create_project(self, current_user: CurrentUser, data: ProjectInput) -> ProjectDTO:
        owner = await self.uow.roles.get_by_key(BuiltinRole.OWNER)
        if owner is None:
            raise RuntimeError("built-in role owner is missing: migrations are not applied")
        project = Project(name=data.name, slug=data.slug, description=data.description or "")
        self.uow.projects.add(project)
        await self._flush_unique_slug(data.slug)
        self.uow.memberships.add(
            Membership(project_id=project.id, user_id=current_user.user_id, role_id=owner.id)
        )
        await self.uow.outbox.add(
            ProjectEvents.membership_changed(
                "member.added",
                project.id,
                current_user.user_id,
                project.acl_version,
                current_user.user_id,
                role_key=owner.key,
            )
        )
        await self.uow.commit()
        await self._access.publish(project.id, current_user.user_id)
        log.info(
            "Создан проект, создатель стал владельцем",
            extra={"event": "project.created", "project_id": str(project.id)},
        )
        return ProjectDTO.from_orm(project)

    async def get_project(self, current_user: CurrentUser, project_id: UUID) -> ProjectDTO:
        await self._access.require(project_id, current_user, Permission.PROJECT_READ)
        project = await self.uow.projects.get_for_member(project_id, current_user.user_id)
        if project is None:
            raise ProjectNotFoundError({"project_id": str(project_id)})
        return ProjectDTO.from_orm(project)

    async def update_project(
        self, current_user: CurrentUser, project_id: UUID, changes: ProjectChanges
    ) -> ProjectDTO:
        await self._access.require(project_id, current_user, Permission.PROJECT_MANAGE)
        project, _ = await self._access.lock_for_write(
            project_id, current_user, Permission.PROJECT_MANAGE, exclusive=True
        )
        name = project.name if changes.name is None else changes.name
        slug = project.slug if changes.slug is None else changes.slug
        description = project.description if changes.description is None else changes.description
        if (name, slug, description) == (project.name, project.slug, project.description):
            return ProjectDTO.from_orm(project)
        project.name, project.slug, project.description = name, slug, description
        await self._flush_unique_slug(project.slug)
        await self.uow.commit()
        return ProjectDTO.from_orm(project)

    async def _flush_unique_slug(self, slug: str) -> None:
        try:
            await self.uow.flush()
        except IntegrityViolationError as exc:
            if exc.constraint == "uq_projects_slug":
                raise ProjectSlugTakenError({"slug": slug}) from exc
            raise

    async def set_avatar(
        self, current_user: CurrentUser, project_id: UUID, data: bytes, content_type: str
    ) -> None:
        await self._access.require(project_id, current_user, Permission.PROJECT_MANAGE)
        if len(data) > cfg.avatars.max_bytes:
            raise AvatarTooLargeError(details={"max_bytes": cfg.avatars.max_bytes})
        avatar_id = uuid7()
        async with self._guard.hold(avatar_id):
            self.uow.avatars.reserve(project_id, avatar_id)
            await self.uow.commit()
            await self._s3.put(f"projects/{project_id}/{avatar_id}", data, content_type)
            try:
                project = await self._lock_avatar(current_user, project_id)
                previous = project.avatar_id
                project.avatar_id = avatar_id
                project.avatar_content_type = content_type
                await self.uow.avatars.publish(avatar_id)
                await self.uow.avatars.retire(project_id, previous)
                await self.uow.flush()
            except ProjectNotFoundError, PermissionDeniedError, PersistenceError:
                await self.uow.rollback()
                await self._cleanup_avatar(project_id, avatar_id)
                raise
            # При потере подтверждения commit новый ключ уже может быть опубликован.
            await self.uow.commit()
        if previous is not None:
            await self._cleanup_avatar(project_id, previous)
        log.info(
            "Аватар проекта установлен",
            extra={"event": "project.avatar_set", "project_id": str(project_id)},
        )

    async def delete_avatar(self, current_user: CurrentUser, project_id: UUID) -> None:
        await self._access.require(project_id, current_user, Permission.PROJECT_MANAGE)
        project = await self._lock_avatar(current_user, project_id)
        previous = project.avatar_id
        project.avatar_id = None
        project.avatar_content_type = None
        await self.uow.avatars.retire(project_id, previous)
        await self.uow.commit()
        if previous is not None:
            await self._cleanup_avatar(project_id, previous)

    async def _lock_avatar(self, current_user: CurrentUser, project_id: UUID) -> Project:
        project = await self.uow.projects.get_for_update(project_id)
        if project is None:
            raise ProjectNotFoundError({"project_id": str(project_id)})
        # Смена роли и старт удаления берут ту же строку. Нужен свежий снимок после ожидания.
        acl = await self.uow.projects.get_acl(project_id, current_user.user_id)
        if acl is None or acl.deletion_version is not None or acl.role_key is None:
            raise ProjectNotFoundError({"project_id": str(project_id)})
        if Permission.PROJECT_MANAGE not in acl.permissions:
            raise PermissionDeniedError(
                {"project_id": str(project_id), "permission": Permission.PROJECT_MANAGE.value},
                {"permission": Permission.PROJECT_MANAGE.value},
            )
        return project

    async def _cleanup_avatar(self, project_id: UUID, avatar_id: UUID) -> None:
        try:
            await self._s3.delete(f"projects/{project_id}/{avatar_id}")
            await self.uow.avatars.finish([avatar_id])
            await self.uow.commit()
        except IntegrationError, PersistenceError:
            log.warning(
                "Уборка аватара не подтверждена",
                extra={"event": "project.avatar_cleanup_failed", "project_id": str(project_id)},
            )

    async def get_avatar(
        self, current_user: CurrentUser, project_id: UUID, version: UUID | None
    ) -> StoredObject:
        async with self.uow.read_before_access():
            avatar_id = await self.uow.projects.get_avatar_id(project_id, current_user.user_id)
        if avatar_id is None or (version is not None and avatar_id != version):
            raise ProjectNotFoundError({"project_id": str(project_id)})
        obj = await self._s3.get(f"projects/{project_id}/{avatar_id}")
        if obj is None and version is None:
            # Между чтением ссылки и GET прежний объект могли заменить и удалить.
            async with self.uow.read_before_access():
                replacement = await self.uow.projects.get_avatar_id(
                    project_id, current_user.user_id
                )
            if replacement is not None and replacement != avatar_id:
                obj = await self._s3.get(f"projects/{project_id}/{replacement}")
        if obj is None:
            raise ProjectNotFoundError({"project_id": str(project_id)})
        return obj
