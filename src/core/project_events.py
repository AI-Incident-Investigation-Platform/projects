from typing import Literal
from uuid import UUID, uuid5

from aiip_kit.messaging.message import Actor, MessageV1

from src.core.access.acl import ACTIVE_LIFECYCLE_VERSION
from src.core.db.models.invitation import Invitation
from src.core.db.models.project import Project


class ProjectEvents:
    @staticmethod
    def project_changed(project: Project, actor_id: UUID) -> MessageV1:
        return MessageV1.event(
            "project.changed",
            "projects",
            {"project_id": str(project.id), "name": project.name, "slug": project.slug},
            project_id=project.id,
            lifecycle_version=ACTIVE_LIFECYCLE_VERSION,
            aggregate_type="project",
            aggregate_id=project.id,
            aggregate_version=project.event_version,
            actor=Actor(kind="user", id=str(actor_id)),
        )

    @staticmethod
    def membership_changed(
        event_type: Literal["member.added", "member.removed", "member.role_changed"],
        project_id: UUID,
        user_id: UUID,
        acl_version: int,
        actor_id: UUID,
        *,
        role_key: str | None = None,
    ) -> MessageV1:
        data = {"project_id": str(project_id), "user_id": str(user_id)}
        if role_key is not None:
            data["role_key"] = role_key
        return MessageV1.event(
            event_type,
            "projects",
            data,
            project_id=project_id,
            lifecycle_version=ACTIVE_LIFECYCLE_VERSION,
            aggregate_type="membership",
            # Идентификатор пары сохраняется при повторном вступлении в проект.
            aggregate_id=uuid5(project_id, str(user_id)),
            aggregate_version=acl_version,
            actor=Actor(kind="user", id=str(actor_id)),
        )

    @staticmethod
    def invitation_created(invitation: Invitation, role_key: str) -> MessageV1:
        return MessageV1.event(
            "invitation.created",
            "projects",
            {
                "project_id": str(invitation.project_id),
                "invitation_id": str(invitation.id),
                "user_id": str(invitation.user_id),
                "invited_by": str(invitation.invited_by),
                "role_key": role_key,
                "expires_at": invitation.expires_at.isoformat(),
            },
            project_id=invitation.project_id,
            lifecycle_version=ACTIVE_LIFECYCLE_VERSION,
            aggregate_type="invitation",
            aggregate_id=invitation.id,
            aggregate_version=1,
            actor=Actor(kind="user", id=str(invitation.invited_by)),
        )
