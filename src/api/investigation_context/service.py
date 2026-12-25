from datetime import datetime
from uuid import UUID

from aiip_kit import errors as kit
from aiip_kit.service_auth.verifier import ServiceTokenVerifier

from src.api.exc.investigation_context import InvalidContextWindowError
from src.core.db.dto.deployment import DeploymentDTO
from src.core.db.dto.monitored_service import MonitoredServiceDTO
from src.core.db.uow import UnitOfWork
from src.core.security.exc import NotAuthenticatedError, ServiceScopeDeniedError


class InvestigationContextService:
    def __init__(self, verifier: ServiceTokenVerifier, uow: UnitOfWork) -> None:
        self._verifier = verifier
        self.uow = uow

    async def _authorize(self, authorization: str | None) -> None:
        scope = "projects.config.read"
        try:
            await self._verifier.verify(authorization, scope)
        except kit.NotAuthenticatedError as exc:
            raise NotAuthenticatedError({"reason": "service_token"}) from exc
        except kit.PermissionDeniedError as exc:
            raise ServiceScopeDeniedError({"scope": scope}) from exc

    async def alert_services(
        self,
        authorization: str | None,
        project_id: UUID,
        environment_id: UUID,
        service_ids: tuple[UUID, ...],
        external_name: str | None,
    ) -> tuple[MonitoredServiceDTO, ...] | None:
        await self._authorize(authorization)
        rows = await self.uow.services.alert_services(
            project_id, environment_id, service_ids, external_name
        )
        return None if rows is None else tuple(MonitoredServiceDTO.from_orm(row) for row in rows)

    async def get(
        self,
        authorization: str | None,
        project_id: UUID,
        environment_id: UUID,
        service_ids: tuple[UUID, ...],
        time_from: datetime,
        time_to: datetime,
    ) -> tuple[tuple[MonitoredServiceDTO, ...], tuple[DeploymentDTO, ...]]:
        await self._authorize(authorization)
        if time_from > time_to:
            raise InvalidContextWindowError

        services = await self.uow.services.list_by_ids(project_id, environment_id, service_ids)
        deployments = await self.uow.deployments.list_for_investigation(
            project_id, environment_id, service_ids, time_from, time_to
        )
        return (
            tuple(MonitoredServiceDTO.from_orm(service) for service in services),
            tuple(DeploymentDTO.from_orm(deployment) for deployment in deployments),
        )
