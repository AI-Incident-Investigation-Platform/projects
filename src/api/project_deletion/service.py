from uuid import UUID

from src.api.exc.project_deletion import ProjectSlugConfirmationError
from src.core.access.exc import PermissionDeniedError, ProjectNotFoundError
from src.core.access.service import ProjectAccess
from src.core.db.enums import BuiltinRole, Permission
from src.core.db.models.project_deletion import ProjectDeletion
from src.core.db.uow import UnitOfWork
from src.core.project_deletion import ProjectCleanup
from src.core.security.dto import CurrentUser


class ProjectDeletionService:
    def __init__(self, uow: UnitOfWork, cleanup: ProjectCleanup, access: ProjectAccess) -> None:
        self._uow = uow
        self._cleanup = cleanup
        self._access = access

    async def request(
        self, project_id: UUID, current_user: CurrentUser, confirm_slug: str
    ) -> ProjectDeletion:
        project = await self._uow.projects.get_for_update(project_id)
        if project is None:
            return await self.get(project_id, current_user)
        member = await self._uow.projects.get_acl(project_id, current_user.user_id)
        if member is None or member.role_key is None:
            raise ProjectNotFoundError({"project_id": str(project_id)})
        if member.role_key != BuiltinRole.OWNER:
            raise PermissionDeniedError(
                {"project_id": str(project_id), "permission": Permission.PROJECT_DELETE}
            )
        if project.slug != confirm_slug:
            raise ProjectSlugConfirmationError
        current = await self._uow.deletions.get_by_id(project_id)
        if current is not None:
            return current
        deletion = await self._cleanup.start(project, current_user.user_id)
        await self._access.publish(project_id, current_user.user_id)
        return deletion

    async def get(self, project_id: UUID, current_user: CurrentUser) -> ProjectDeletion:
        current = await self._uow.deletions.get_by_id(project_id)
        if current is not None:
            original_requester = self._cleanup.requester_digest(project_id, current_user.user_id)
            if current.requester_digest == original_requester:
                return current
            if current.finished_at is None:
                member = await self._uow.projects.get_acl(project_id, current_user.user_id)
                if member is not None and member.role_key == BuiltinRole.OWNER:
                    return current
        raise ProjectNotFoundError({"project_id": str(project_id)})
