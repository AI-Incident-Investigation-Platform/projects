from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from src.core.db.enums import DeploymentStatus


class DeploymentIngest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_event_id: str = Field(min_length=1)
    project_id: UUID
    environment_id: UUID
    service_id: UUID
    version: str = Field(min_length=1)
    commit_sha: str | None = None
    deployed_at: AwareDatetime
    status: DeploymentStatus
    source: str = Field(min_length=1)
    source_url: str | None = None


class DeploymentReceivedData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    receipt_id: UUID
    token_id: UUID
    environment_id: UUID
    payload: DeploymentIngest
