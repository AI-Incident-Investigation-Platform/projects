from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from src.api.exc.environments import EnvironmentNotFoundError
from src.api.exc.monitored_services import (
    DependencyInvalidError,
    ServiceEnvironmentInvalidError,
    ServiceHasDeploymentsError,
    ServiceHasLinksError,
    ServiceNameTakenError,
    ServiceNotFoundError,
)
from src.api.monitored_services.dto import (
    Dependency,
    ServiceChanges,
    ServiceHealth,
    ServiceInput,
    Topology,
    TopologyEdge,
)
from src.core.access.exc import ProjectNotFoundError
from src.core.access.service import ProjectAccess
from src.core.catalog_references import CatalogReferences, ReferencesUnavailableError
from src.core.db.dto.monitored_service import MonitoredServiceDTO
from src.core.db.enums import Permission
from src.core.db.exc import IntegrityViolationError
from src.core.db.models.monitored_service import MonitoredService
from src.core.db.pagination import Page
from src.core.db.uow import UnitOfWork
from src.core.security.dto import CurrentUser


class CatalogConfig(Protocol):
    async def lock_catalog(self, user: CurrentUser, project_id: UUID) -> None: ...

    async def commit_catalog(self, user: CurrentUser, project_id: UUID) -> None: ...


class MonitoredServiceService:
    def __init__(
        self,
        uow: UnitOfWork,
        access: ProjectAccess,
        config: CatalogConfig,
        references: CatalogReferences,
    ) -> None:
        self._references = references
        self.uow = uow
        self._access = access
        self._config = config

    async def validate_catalog(
        self, current_user: CurrentUser, project_id: UUID, kind: str, ids: list[UUID]
    ) -> None:
        await self._access.require(project_id, current_user, Permission.PROJECT_READ)
        await self.uow.catalog_guards.advance_many(project_id, kind, ids)
        repository = self.uow.services if kind == "service" else self.uow.environments
        if not await repository.contains_all(project_id, ids):
            if kind == "environment":
                raise EnvironmentNotFoundError({"project_id": str(project_id)})
            raise ServiceNotFoundError({"project_id": str(project_id)})
        await self.uow.commit()

    async def list_services(
        self,
        current_user: CurrentUser,
        project_id: UUID,
        environment_id: UUID | None,
        page: int,
        per_page: int,
    ) -> Page[MonitoredServiceDTO]:
        await self._access.require(project_id, current_user, Permission.PROJECT_READ)
        rows, total = await self.uow.services.list_for_project(
            project_id, environment_id, page, per_page
        )
        return Page.from_rows(rows, page, per_page, total, MonitoredServiceDTO.from_orm)

    async def create_service(
        self, current_user: CurrentUser, project_id: UUID, data: ServiceInput
    ) -> MonitoredServiceDTO:
        await self._config.lock_catalog(current_user, project_id)
        await self._require_environment(project_id, data.environment_id)
        service = MonitoredService(
            project_id=project_id,
            environment_id=data.environment_id,
            name=data.name,
            external_names=list(data.external_names),
            description=data.description or "",
            repository_url=data.repository_url,
            health_url=data.health_url,
        )
        self.uow.services.add(service)
        await self._flush_unique_name(data.name)
        await self._config.commit_catalog(current_user, project_id)
        return MonitoredServiceDTO.from_orm(service)

    async def get_service(self, current_user: CurrentUser, service_id: UUID) -> MonitoredServiceDTO:
        service = await self._load(current_user, service_id, Permission.PROJECT_READ)
        return MonitoredServiceDTO.from_orm(service)

    async def delete_service(self, current_user: CurrentUser, service_id: UUID) -> None:
        service = await self._load(current_user, service_id, Permission.PROJECT_MANAGE)
        async with self.uow.read_before_access():
            snapshot = await self.uow.catalog_guards.snapshot(
                service.project_id, "service", [service_id]
            )
        if await self._references.has_links(current_user, service.project_id, service_id):
            raise ServiceHasLinksError({"service_id": str(service_id)})
        await self._config.lock_catalog(current_user, service.project_id)
        if not await self.uow.catalog_guards.unchanged(service.project_id, "service", snapshot):
            raise ReferencesUnavailableError()
        service = await self._lock_service(service_id)
        await self._require_no_deployments(service_id)
        await self.uow.services.delete(service)
        await self.uow.flush()
        await self._config.commit_catalog(current_user, service.project_id)

    async def _lock_service(self, service_id: UUID) -> MonitoredService:
        service = await self.uow.services.get_for_update(service_id)
        if service is None:
            raise ServiceNotFoundError({"service_id": str(service_id)})
        return service

    async def _require_no_deployments(self, service_id: UUID) -> None:
        if await self.uow.deployments.has_for_service(service_id):
            raise ServiceHasDeploymentsError({"service_id": str(service_id)})

    async def update_service(
        self, current_user: CurrentUser, service_id: UUID, changes: ServiceChanges
    ) -> MonitoredServiceDTO:
        service = await self._load(current_user, service_id, Permission.PROJECT_MANAGE)
        await self._config.lock_catalog(current_user, service.project_id)
        service = await self._lock_service(service_id)
        if changes.environment_id is not None and changes.environment_id != service.environment_id:
            await self._require_environment(service.project_id, changes.environment_id)
            await self._require_no_deployments(service_id)
            service.environment_id = changes.environment_id
        if changes.name is not None:
            service.name = changes.name
        if changes.external_names is not None:
            service.external_names = list(changes.external_names)
        if changes.description is not None:
            service.description = changes.description
        if "repository_url" in changes.provided:
            service.repository_url = changes.repository_url
        if "health_url" in changes.provided:
            service.health_url = changes.health_url
        await self._flush_unique_name(service.name)
        await self._config.commit_catalog(current_user, service.project_id)
        return MonitoredServiceDTO.from_orm(service)

    async def _load(
        self, current_user: CurrentUser, service_id: UUID, permission: Permission
    ) -> MonitoredService:
        async with self.uow.read_before_access():
            service = await self.uow.services.get_by_id(service_id)
        if service is None:
            raise ServiceNotFoundError({"service_id": str(service_id)})
        try:
            await self._access.require(service.project_id, current_user, permission)
        except ProjectNotFoundError as exc:
            # не участник не узнаёт, что сервис существует
            raise ServiceNotFoundError({"service_id": str(service_id)}) from exc
        return service

    async def _require_environment(self, project_id: UUID, environment_id: UUID) -> None:
        environment = await self.uow.environments.get_by_id(environment_id)
        if environment is None or environment.project_id != project_id:
            raise ServiceEnvironmentInvalidError(
                {"project_id": str(project_id), "environment_id": str(environment_id)},
                {"environment_id": str(environment_id)},
            )

    async def _flush_unique_name(self, name: str) -> None:
        try:
            await self.uow.flush()
        except IntegrityViolationError as exc:
            if exc.constraint == "uq_monitored_services_environment_id_name":
                raise ServiceNameTakenError({"name": name}) from exc
            raise

    async def list_dependencies(
        self, current_user: CurrentUser, service_id: UUID
    ) -> tuple[Dependency, ...]:
        service = await self._load(current_user, service_id, Permission.PROJECT_READ)
        rows = await self.uow.dependencies.list_for_service(service.project_id, service_id)
        return tuple(Dependency(row.from_service_id, row.to_service_id, row.kind) for row in rows)

    async def set_dependency(
        self, current_user: CurrentUser, service_id: UUID, to_service_id: UUID, kind: str
    ) -> None:
        service = await self._load(current_user, service_id, Permission.PROJECT_MANAGE)
        if service_id == to_service_id:
            raise DependencyInvalidError({"from_service_id": str(service_id)})
        await self._access.lock_for_write(
            service.project_id, current_user, Permission.PROJECT_MANAGE
        )
        target = await self.uow.services.get_by_id(to_service_id)
        if target is None or target.project_id != service.project_id:
            raise DependencyInvalidError({"to_service_id": str(to_service_id)})
        await self.uow.dependencies.upsert(service.project_id, service_id, to_service_id, kind)
        await self.uow.commit()

    async def delete_dependency(
        self, current_user: CurrentUser, service_id: UUID, to_service_id: UUID
    ) -> None:
        service = await self._load(current_user, service_id, Permission.PROJECT_MANAGE)
        await self._access.lock_for_write(
            service.project_id, current_user, Permission.PROJECT_MANAGE
        )
        await self.uow.dependencies.delete(service_id, to_service_id, None)
        await self.uow.commit()

    async def health_counts(
        self, current_user: CurrentUser, project_id: UUID, environment_id: UUID | None
    ) -> tuple[int, int]:
        await self._access.require(project_id, current_user, Permission.PROJECT_READ)
        return await self.uow.services.health_counts(project_id, environment_id, datetime.now(UTC))

    async def topology(
        self, current_user: CurrentUser, project_id: UUID, environment_id: UUID
    ) -> Topology:
        await self._access.require(project_id, current_user, Permission.PROJECT_READ)
        services = await self.uow.services.topology_health(project_id, environment_id, 1000)
        service_ids = {service_id for service_id, _ in services}
        now = datetime.now(UTC)
        health = []
        for service_id, row in services:
            if row is None or row.expires_at <= now:
                health.append(
                    ServiceHealth(
                        service_id=service_id,
                        status="unknown",
                        error_rate_pct=None,
                        latency_p95_ms=None,
                        updated_at=now,
                    )
                )
            else:
                health.append(
                    ServiceHealth(
                        service_id=row.service_id,
                        status=row.status,
                        error_rate_pct=row.error_rate_pct,
                        latency_p95_ms=row.latency_p95_ms,
                        updated_at=row.updated_at,
                    )
                )
        edges = tuple(
            TopologyEdge(
                from_service_id=edge.from_service_id,
                to_service_id=edge.to_service_id,
                evidence_source=edge.evidence_source,
                last_observed_at=edge.last_observed_at,
            )
            for edge in await self.uow.topology.list_edges(project_id)
            if edge.from_service_id in service_ids and edge.to_service_id in service_ids
        )
        return Topology(services=tuple(health), edges=edges, generated_at=now)

    async def service_health(self, current_user: CurrentUser, service_id: UUID) -> ServiceHealth:
        service = await self._load(current_user, service_id, Permission.PROJECT_READ)
        row = await self.uow.health.get(service.id)
        if row is None or row.expires_at <= datetime.now(UTC):
            return ServiceHealth(
                service_id=service.id,
                status="unknown",
                error_rate_pct=None,
                latency_p95_ms=None,
                updated_at=datetime.now(UTC),
            )
        return ServiceHealth(
            service_id=row.service_id,
            status=row.status,
            error_rate_pct=row.error_rate_pct,
            latency_p95_ms=row.latency_p95_ms,
            updated_at=row.updated_at,
        )
