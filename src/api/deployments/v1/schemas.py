from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict

from src.core.db.enums import DeploymentStatus


class DeploymentResponse(BaseModel):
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
    source_url: str | None


class DeploymentsPageResponse(BaseModel):
    items: list[DeploymentResponse]
    page: int
    per_page: int
    total: int
    pages: int
