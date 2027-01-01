from datetime import UTC, datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.core.db.dto.invitation import InvitationDTO
from src.core.db.enums import InvitationStatus
from src.core.s3.service import S3Service


class InvitationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID
    role: str = Field(min_length=1, max_length=32)


class InvitationProjectResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    avatar_url: str | None = None


class InvitationRoleResponse(BaseModel):
    key: str
    name: str


class InvitationResponse(BaseModel):
    id: UUID
    project: InvitationProjectResponse
    user_id: UUID
    role: InvitationRoleResponse
    invited_by: UUID
    status: InvitationStatus
    created_at: datetime
    expires_at: datetime
    responded_at: datetime | None

    @classmethod
    def for_recipient(cls, invitation: InvitationDTO, user_id: UUID) -> Self:
        item = cls.model_validate(invitation, from_attributes=True)
        if (
            item.user_id == user_id
            and item.status == InvitationStatus.PENDING
            and item.expires_at > datetime.now(UTC)
        ):
            item.project.avatar_url = S3Service.avatar_url(
                invitation.project.id, invitation.project.avatar_id
            )
        return item


class InvitationsResponse(BaseModel):
    items: list[InvitationResponse]
