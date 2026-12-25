from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict

from src.core.db.enums import DeploymentStatus


class AlertServicesRequest(BaseModel):
    environment_id: UUID
    service_ids: tuple[UUID, ...]
    external_name: str | None = None


class ContextServiceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    environment_id: UUID
    name: str
    external_names: tuple[str, ...]
    created_at: AwareDatetime


class ContextDeploymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    environment_id: UUID
    service_id: UUID
    version: str
    commit_sha: str | None
    deployed_at: AwareDatetime
    status: DeploymentStatus
    source: str


class InvestigationContextResponse(BaseModel):
    services: tuple[ContextServiceResponse, ...]
    deployments: tuple[ContextDeploymentResponse, ...]
