from uuid import UUID

from src.api.exc.deployments import DeploymentNotFoundError
from src.api.exc.monitored_services import ServiceNotFoundError
from src.core.access.service import ProjectAccess
from src.core.db.dto.deployment import DeploymentDTO
from src.core.db.enums import Permission
from src.core.db.pagination import Page
from src.core.db.uow import UnitOfWork
from src.core.security.dto import CurrentUser


class DeploymentReadService:
    def __init__(self, uow: UnitOfWork, access: ProjectAccess) -> None:
        self.uow = uow
        self._access = access

    async def list_for_project(
        self,
        current_user: CurrentUser,
        project_id: UUID,
        environment_id: UUID | None,
        service_id: UUID | None,
        page: int,
        per_page: int,
    ) -> Page[DeploymentDTO]:
        await self._access.require(project_id, current_user, Permission.PROJECT_READ)
        rows, total = await self.uow.deployments.list_for_project(
            project_id, environment_id, service_id, page, per_page
        )
        return Page.from_rows(rows, page, per_page, total, DeploymentDTO.from_orm)

    async def list_for_service(
        self,
        current_user: CurrentUser,
        service_id: UUID,
        page: int,
        per_page: int,
    ) -> Page[DeploymentDTO]:
        async with self.uow.read_before_access():
            service = await self.uow.services.get_by_id(service_id)
        if service is None:
            raise ServiceNotFoundError({"service_id": str(service_id)})
        await self._access.require(service.project_id, current_user, Permission.PROJECT_READ)
        rows, total = await self.uow.deployments.list_for_project(
            service.project_id, service.environment_id, service_id, page, per_page
        )
        return Page.from_rows(rows, page, per_page, total, DeploymentDTO.from_orm)

    async def get(self, current_user: CurrentUser, deployment_id: UUID) -> DeploymentDTO:
        async with self.uow.read_before_access():
            deployment = await self.uow.deployments.get_by_id(deployment_id)
        if deployment is None:
            raise DeploymentNotFoundError({"deployment_id": str(deployment_id)})
        await self._access.require(deployment.project_id, current_user, Permission.PROJECT_READ)
        return DeploymentDTO.from_orm(deployment)
