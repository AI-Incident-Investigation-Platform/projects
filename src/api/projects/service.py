import logging
from uuid import UUID

from src.api.exc.projects import ProjectSlugTakenError
from src.api.projects.dto import ProjectChanges, ProjectInput
from src.core.access.exc import ProjectNotFoundError
from src.core.access.service import ProjectAccess
from src.core.config import cfg
from src.core.db.dto.project import ProjectDTO
from src.core.db.enums import BuiltinRole, Permission
from src.core.db.exc import IntegrityViolationError
from src.core.db.models.membership import Membership
from src.core.db.models.project import Project
from src.core.db.pagination import Page
from src.core.db.uow import UnitOfWork
from src.core.project_events import ProjectEvents
from src.core.s3.dto import StoredObject
from src.core.s3.service import S3Service
from src.core.security.dto import CurrentUser

log = logging.getLogger(__name__)


class ProjectService:
    def __init__(self, uow: UnitOfWork, access: ProjectAccess, s3: S3Service) -> None:
        self._uow = uow
        self._access = access
        self._s3 = s3

    async def list_projects(
        self, current_user: CurrentUser, page: int, per_page: int
    ) -> Page[ProjectDTO]:
        rows, total = await self._uow.projects.list_for_member(current_user.user_id, page, per_page)
        return Page.from_rows(rows, page, per_page, total, ProjectDTO.from_orm)

    async def create_project(self, current_user: CurrentUser, data: ProjectInput) -> ProjectDTO:
        owner = await self._uow.roles.get_by_key(BuiltinRole.OWNER)
        if owner is None:
            raise RuntimeError("built-in role owner is missing: migrations are not applied")
        project = Project(name=data.name, slug=data.slug, description=data.description or "")
        self._uow.projects.add(project)
        await self._flush_unique_slug(data.slug)
        self._uow.memberships.add(
            Membership(project_id=project.id, user_id=current_user.user_id, role_id=owner.id)
        )
        await self._uow.outbox.add(ProjectEvents.project_changed(project, current_user.user_id))
        await self._uow.outbox.add(
            ProjectEvents.membership_changed(
                "member.added",
                project.id,
                current_user.user_id,
                project.acl_version,
                current_user.user_id,
                role_key=owner.key,
            )
        )
        await self._uow.commit()
        await self._access.publish(project.id, current_user.user_id)
        log.info(
            "Создан проект, создатель стал владельцем",
            extra={"event": "project.created", "project_id": str(project.id)},
        )
        return ProjectDTO.from_orm(project)

    async def get_project(self, current_user: CurrentUser, project_id: UUID) -> ProjectDTO:
        await self._access.require(project_id, current_user, Permission.PROJECT_READ)
        return ProjectDTO.from_orm(await self._load(project_id))

    async def update_project(
        self, current_user: CurrentUser, project_id: UUID, changes: ProjectChanges
    ) -> ProjectDTO:
        await self._access.require(project_id, current_user, Permission.PROJECT_MANAGE)
        project = await self._uow.projects.get_for_update(project_id)
        if project is None:
            raise ProjectNotFoundError({"project_id": str(project_id)})
        name = project.name if changes.name is None else changes.name
        slug = project.slug if changes.slug is None else changes.slug
        description = project.description if changes.description is None else changes.description
        if (name, slug, description) == (project.name, project.slug, project.description):
            return ProjectDTO.from_orm(project)
        project.name, project.slug, project.description = name, slug, description
        project.event_version += 1
        await self._flush_unique_slug(project.slug)
        await self._uow.outbox.add(ProjectEvents.project_changed(project, current_user.user_id))
        await self._uow.commit()
        return ProjectDTO.from_orm(project)

    async def _load(self, project_id: UUID) -> Project:
        project = await self._uow.projects.get_by_id(project_id)
        if project is None:
            raise ProjectNotFoundError({"project_id": str(project_id)})
        return project

    async def _flush_unique_slug(self, slug: str) -> None:
        try:
            await self._uow.flush()
        except IntegrityViolationError as exc:
            if exc.constraint == "uq_projects_slug":
                raise ProjectSlugTakenError({"slug": slug}) from exc
            raise

    async def set_avatar(
        self, current_user: CurrentUser, project_id: UUID, data: bytes, content_type: str
    ) -> None:
        await self._access.require(project_id, current_user, Permission.PROJECT_MANAGE)
        if len(data) > cfg.avatars.max_bytes:
            raise ValueError("avatar too large")
        import uuid as _u

        avatar_id = _u.uuid7()
        project = await self._uow.projects.get_for_update(project_id)
        if project is None:
            raise ProjectNotFoundError({"project_id": str(project_id)})
        await self._s3.put(f"projects/{project_id}/{avatar_id}", data, content_type)
        previous = project.avatar_id
        project.avatar_id = avatar_id
        project.avatar_content_type = content_type
        await self._uow.commit()
        if previous is not None:
            try:
                await self._s3.delete(f"projects/{project_id}/{previous}")
            except Exception:
                log.warning(
                    "Не удалось удалить старый аватар", extra={"project_id": str(project_id)}
                )
        log.info(
            "Аватар проекта установлен",
            extra={"event": "project.avatar_set", "project_id": str(project_id)},
        )

    async def delete_avatar(self, current_user: CurrentUser, project_id: UUID) -> None:
        await self._access.require(project_id, current_user, Permission.PROJECT_MANAGE)
        project = await self._uow.projects.get_for_update(project_id)
        if project is None:
            raise ProjectNotFoundError({"project_id": str(project_id)})
        previous = project.avatar_id
        project.avatar_id = None
        project.avatar_content_type = None
        await self._uow.commit()
        if previous is not None:
            try:
                await self._s3.delete(f"projects/{project_id}/{previous}")
            except Exception:
                log.warning("Не удалось удалить аватар", extra={"project_id": str(project_id)})

    async def get_avatar(self, project_id: UUID) -> StoredObject:

        project = await self._uow.projects.get_for_update(project_id)
        if project is None or project.avatar_id is None:
            raise ProjectNotFoundError({"project_id": str(project_id)})
        obj = await self._s3.get(f"projects/{project_id}/{project.avatar_id}")
        if obj is None:
            raise ProjectNotFoundError({"project_id": str(project_id)})
        return obj
