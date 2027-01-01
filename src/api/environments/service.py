from uuid import UUID

from src.api.environments.dto import EnvironmentChanges, EnvironmentInput
from src.api.exc.environments import (
    EnvironmentHasIntegrationsError,
    EnvironmentHasRulesError,
    EnvironmentHasServicesError,
    EnvironmentNotFoundError,
    EnvironmentSlugTakenError,
)
from src.core.access.exc import ProjectNotFoundError
from src.core.access.service import ProjectAccess
from src.core.api_tokens.cache import ApiTokenCache
from src.core.catalog_references import CatalogReferences, ReferencesUnavailableError
from src.core.db.dto.environment import EnvironmentDTO
from src.core.db.enums import Permission
from src.core.db.exc import IntegrityViolationError
from src.core.db.models.environment import Environment
from src.core.db.pagination import Page
from src.core.db.uow import UnitOfWork
from src.core.security.dto import CurrentUser


class EnvironmentService:
    def __init__(
        self,
        uow: UnitOfWork,
        access: ProjectAccess,
        cache: ApiTokenCache,
        references: CatalogReferences,
    ) -> None:
        self._references = references
        self.uow = uow
        self._access = access
        self._cache = cache

    async def list_environments(
        self, current_user: CurrentUser, project_id: UUID, page: int, per_page: int
    ) -> Page[EnvironmentDTO]:
        await self._access.require(project_id, current_user, Permission.PROJECT_READ)
        rows, total = await self.uow.environments.list_for_project(project_id, page, per_page)
        return Page.from_rows(rows, page, per_page, total, EnvironmentDTO.from_orm)

    async def create_environment(
        self, current_user: CurrentUser, project_id: UUID, data: EnvironmentInput
    ) -> EnvironmentDTO:
        await self._access.require(project_id, current_user, Permission.PROJECT_MANAGE)
        await self._access.lock_for_write(project_id, current_user, Permission.PROJECT_MANAGE)
        environment = Environment(
            project_id=project_id,
            name=data.name,
            slug=data.slug,
            is_production=data.is_production,
        )
        self.uow.environments.add(environment)
        await self._flush_unique_slug(data.slug)
        await self.uow.commit()
        return EnvironmentDTO.from_orm(environment)

    async def update_environment(
        self, current_user: CurrentUser, environment_id: UUID, changes: EnvironmentChanges
    ) -> EnvironmentDTO:
        async with self.uow.read_before_access():
            environment = await self.uow.environments.get_by_id(environment_id)
        if environment is None:
            raise EnvironmentNotFoundError({"environment_id": str(environment_id)})
        try:
            await self._access.require(
                environment.project_id, current_user, Permission.PROJECT_MANAGE
            )
            await self._access.lock_for_write(
                environment.project_id, current_user, Permission.PROJECT_MANAGE
            )
        except ProjectNotFoundError as exc:
            # не участник не узнаёт, что окружение существует
            raise EnvironmentNotFoundError({"environment_id": str(environment_id)}) from exc
        environment = await self.uow.environments.get_for_update(environment_id)
        if environment is None:
            raise EnvironmentNotFoundError({"environment_id": str(environment_id)})
        if changes.name is not None:
            environment.name = changes.name
        if changes.slug is not None:
            environment.slug = changes.slug
        if changes.is_production is not None:
            environment.is_production = changes.is_production
        await self._flush_unique_slug(environment.slug)
        await self.uow.commit()
        return EnvironmentDTO.from_orm(environment)

    async def delete_environment(self, current_user: CurrentUser, environment_id: UUID) -> None:
        async with self.uow.read_before_access():
            environment = await self.uow.environments.get_by_id(environment_id)
        if environment is None:
            raise EnvironmentNotFoundError({"environment_id": str(environment_id)})
        try:
            await self._access.require(
                environment.project_id, current_user, Permission.PROJECT_MANAGE
            )
        except ProjectNotFoundError as exc:
            raise EnvironmentNotFoundError({"environment_id": str(environment_id)}) from exc
        project_id = environment.project_id
        async with self.uow.read_before_access():
            snapshot = await self.uow.catalog_guards.snapshot(
                project_id, "environment", [environment_id]
            )
        if await self._references.has_connector(current_user, project_id, environment_id):
            raise EnvironmentHasIntegrationsError({"environment_id": str(environment_id)})
        try:
            await self._access.lock_for_write(
                project_id, current_user, Permission.PROJECT_MANAGE, exclusive=True
            )
        except ProjectNotFoundError as exc:
            raise EnvironmentNotFoundError({"environment_id": str(environment_id)}) from exc
        if not await self.uow.catalog_guards.unchanged(project_id, "environment", snapshot):
            raise ReferencesUnavailableError()
        environment = await self.uow.environments.get_for_update(environment_id)
        if environment is None:
            raise EnvironmentNotFoundError({"environment_id": str(environment_id)})
        if await self.uow.services.has_services(environment_id):
            raise EnvironmentHasServicesError({"environment_id": str(environment_id)})
        config = await self.uow.config.latest(project_id)
        if config is not None and any(
            rule.get("environment_id") == str(environment_id)
            for rule in config.payload.get("rules", [])
        ):
            raise EnvironmentHasRulesError({"environment_id": str(environment_id)})
        hashes = await self.uow.api_tokens.hashes_for_environment(environment_id)
        await self.uow.environments.delete(environment)
        await self.uow.commit()
        await self._cache.invalidate_deleted(hashes)

    async def _flush_unique_slug(self, slug: str) -> None:
        try:
            await self.uow.flush()
        except IntegrityViolationError as exc:
            if exc.constraint == "uq_environments_project_id_slug":
                raise EnvironmentSlugTakenError({"slug": slug}) from exc
            raise
