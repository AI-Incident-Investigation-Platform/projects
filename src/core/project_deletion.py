from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Literal
from uuid import UUID

from aiip_kit.messaging.message import Actor, MessageV1
from aiip_kit.messaging.topology import Destination

from src.core.db.models.project import Project
from src.core.db.models.project_deletion import ProjectDeletion
from src.core.db.uow import UnitOfWork


class ProjectCleanup:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    @staticmethod
    def requester_digest(project_id: UUID, user_id: UUID) -> str:
        return sha256(project_id.bytes + user_id.bytes).hexdigest()

    async def start(self, project: Project, user_id: UUID) -> ProjectDeletion:
        now = datetime.now(UTC)
        project.acl_version += 1
        deletion = ProjectDeletion(
            project_id=project.id,
            lifecycle_version=2,
            requester_digest=self.requester_digest(project.id, user_id),
            started_at=now,
            finished_at=None,
            next_attempt_at=now + timedelta(minutes=1),
            participants={
                service: {"status": "pending", "attempts": 1, "last_error": None}
                for service in ("content", "incidents", "integrations", "notifications")
            },
        )
        self.uow.deletions.add(deletion)
        await self._publish(deletion, list(deletion.participants))
        await self.uow.outbox.add(
            MessageV1.event(
                "control.project.deleting",
                "projects",
                {"project_id": str(project.id)},
                project_id=project.id,
                lifecycle_version=deletion.lifecycle_version,
            ),
            Destination.live("projects", "control.project.deleting"),
        )
        await self.uow.commit()
        return deletion

    async def accept(self, project_id: UUID, lifecycle_version: int, participant: str) -> None:
        project = await self.uow.projects.get_for_update(project_id)
        if project is None:
            return
        deletion = await self.uow.deletions.get_for_update(project_id)
        if deletion is None or deletion.lifecycle_version != lifecycle_version:
            return
        state = deletion.participants.get(participant)
        if state is None or state["status"] == "done":
            return
        deletion.participants = {
            **deletion.participants,
            participant: {**state, "status": "done", "last_error": None},
        }
        if all(entry["status"] == "done" for entry in deletion.participants.values()):
            deletion.finished_at = datetime.now(UTC)
            await self.uow.avatars.retire(project.id, project.avatar_id)
            await self.uow.projects.remove(project)
        await self.uow.commit()

    async def maintain(self) -> float | Literal["busy"] | None:
        now = datetime.now(UTC)
        retry, finished = await self.uow.deletions.deadlines()
        expires = finished + timedelta(days=7) if finished is not None else None
        due = min((t for t in (retry, expires) if t is not None), default=None)
        if due is None or due > now:
            await self.uow.commit()
            return None if due is None else (due - now).total_seconds()
        deletion = await self.uow.deletions.claim_retry(now)
        if deletion is not None:
            participants = [
                name
                for name, state in deletion.participants.items()
                if state["status"] == "pending"
            ]
            deletion.participants = {
                name: (
                    {
                        **state,
                        "attempts": state["attempts"] + 1,
                        "last_error": "cleanup_ack_timeout",
                    }
                    if name in participants
                    else state
                )
                for name, state in deletion.participants.items()
            }
            attempts = max(state["attempts"] for state in deletion.participants.values())
            deletion.next_attempt_at = now + timedelta(minutes=min(60, 2 ** min(attempts, 6)))
            await self._publish(deletion, participants)
        purge = expires is not None and expires <= now
        if purge:
            await self.uow.deletions.forget_completed_before(now - timedelta(days=7))
        await self.uow.commit()
        return 0 if deletion is not None or purge else "busy"

    async def _publish(self, deletion: ProjectDeletion, participants: list[str]) -> None:
        await self.uow.outbox.add(
            MessageV1.event(
                "project.deleting",
                "projects",
                {
                    "project_id": str(deletion.project_id),
                    "lifecycle_version": deletion.lifecycle_version,
                    "participants": participants,
                },
                project_id=deletion.project_id,
                lifecycle_version=deletion.lifecycle_version,
                aggregate_type="project",
                aggregate_id=deletion.project_id,
                aggregate_version=deletion.lifecycle_version,
                actor=Actor(kind="service", id="projects"),
            )
        )
