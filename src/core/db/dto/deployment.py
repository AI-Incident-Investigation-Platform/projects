from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from src.core.db.dto.base import BaseDTO
from src.core.db.enums import DeploymentStatus


@dataclass(frozen=True)
class DeploymentData(BaseDTO):
    project_id: UUID
    environment_id: UUID
    service_id: UUID
    source: str
    source_event_id: str
    version: str
    commit_sha: str | None
    deployed_at: datetime
    status: DeploymentStatus
    source_url: str | None


@dataclass(frozen=True)
class DeploymentDTO(DeploymentData):
    id: UUID
