from datetime import UTC, datetime
from uuid import UUID

from aiip_kit import errors as kit
from aiip_kit.service_auth.verifier import ServiceTokenVerifier

from src.api.catalog.dto import Catalog, CatalogEntry, Dependency
from src.core.db.uow import UnitOfWork
from src.core.security.exc import NotAuthenticatedError, ServiceScopeDeniedError


class ProjectCatalogService:
    def __init__(self, uow: UnitOfWork, verifier: ServiceTokenVerifier) -> None:
        self.uow = uow
        self._verifier = verifier

    async def get(self, authorization: str | None, project_id: UUID) -> Catalog:
        scope = "projects.catalog.read"
        try:
            await self._verifier.verify(authorization, scope)
        except kit.NotAuthenticatedError as exc:
            raise NotAuthenticatedError({"reason": "service_token"}) from exc
        except kit.PermissionDeniedError as exc:
            raise ServiceScopeDeniedError({"scope": scope}) from exc
        entries = await self.uow.services.catalog_entries(project_id)
        dependencies = await self.uow.dependencies.list_for_project(project_id)
        by_service: dict[UUID, list[Dependency]] = {}
        for dependency in dependencies:
            by_service.setdefault(dependency.from_service_id, []).append(
                Dependency(
                    from_service_id=dependency.from_service_id,
                    to_service_id=dependency.to_service_id,
                    kind=dependency.kind,
                )
            )
        return Catalog(
            project_id=project_id,
            services=tuple(
                CatalogEntry(
                    id=service_id,
                    external_names=tuple(names),
                    dependencies=tuple(by_service.get(service_id, [])),
                )
                for service_id, names in entries
            ),
            generated_at=datetime.now(UTC),
        )
