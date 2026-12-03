from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from src.core.db.models.project_deletion import ProjectDeletion


class ProjectDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm_slug: str = Field(min_length=1, max_length=80)


class CleanupParticipantResponse(BaseModel):
    service: str
    status: Literal["pending", "done"]
    attempts: int
    last_error: str | None


class ProjectDeletionResponse(BaseModel):
    project_id: UUID
    lifecycle_version: int
    status: Literal["deleting", "deleted"]
    started_at: AwareDatetime
    participants: list[CleanupParticipantResponse]

    @classmethod
    def from_record(cls, row: ProjectDeletion) -> ProjectDeletionResponse:
        return cls(
            project_id=row.project_id,
            lifecycle_version=row.lifecycle_version,
            status="deleted" if row.finished_at is not None else "deleting",
            started_at=row.started_at,
            participants=[
                CleanupParticipantResponse.model_validate(
                    {"service": name, **row.participants[name]}
                )
                for name in sorted(row.participants)
            ],
        )
