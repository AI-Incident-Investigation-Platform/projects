import logging
from uuid import UUID

from src.api.exc.members import (
    LastOwnerError,
    MemberNotFoundError,
    OwnerTransferRequiredError,
    OwnRoleChangeError,
    RoleInvalidError,
)
from src.core.access.service import ProjectAccess
from src.core.config import cfg
from src.core.db.dto.member import MemberDTO
from src.core.db.dto.role import RoleDTO
from src.core.db.enums import BuiltinRole, Permission
from src.core.db.models.membership import Membership
from src.core.db.models.project import Project
from src.core.db.uow import UnitOfWork
from src.core.email.dto import EmailLetter
from src.core.email.enums import EmailTemplate
from src.core.email.service import EmailService
from src.core.errors import ErrorReport, IntegrationError
from src.core.project_events import ProjectEvents
from src.core.security.dto import CurrentUser
from src.core.users.service import UsersService

log = logging.getLogger(__name__)


class MemberService:
    """Участники проекта и их роли.

    Тронуть участника и назначить роль можно, только если права его роли и новой
    роли есть у тебя: так admin не трогает owner'а без особых случаев в коде.
    Свою роль не меняют; выйти из проекта может любой участник. Последний
    владелец (право `ownership.manage`) не уходит и не теряет роль.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        access: ProjectAccess,
        users: UsersService,
        email: EmailService,
    ) -> None:
        self._uow = uow
        self._access = access
        self._users = users
        self._email = email

    async def list_members(
        self, current_user: CurrentUser, project_id: UUID
    ) -> tuple[MemberDTO, ...]:
        await self._access.require(project_id, current_user, Permission.PROJECT_READ)
        members = await self._uow.memberships.list_for_project(project_id)
        return tuple(MemberDTO.from_orm(member) for member in members)

    async def list_roles(self, current_user: CurrentUser, project_id: UUID) -> tuple[RoleDTO, ...]:
        await self._access.require(project_id, current_user, Permission.PROJECT_READ)
        return tuple(RoleDTO.from_orm(role) for role in await self._uow.roles.list_all())

    async def change_role(
        self, current_user: CurrentUser, project_id: UUID, user_id: UUID, role_key: str
    ) -> MemberDTO:
        granter = await self._access.require(project_id, current_user, Permission.MEMBER_MANAGE)
        if user_id == current_user.user_id:
            raise OwnRoleChangeError({"project_id": str(project_id)})
        member = await self._get_member(project_id, user_id)
        self._access.require_grantable(granter, member.role.permissions, member.role.key)
        role = await self._uow.roles.get_by_key(role_key)
        if role is None:
            raise RoleInvalidError({"role": role_key}, {"role": role_key})
        self._access.require_grantable(granter, role.permissions, role.key)
        if role.key == BuiltinRole.OWNER:
            raise OwnerTransferRequiredError({"role": role_key}, {"role": role_key})
        if Permission.OWNERSHIP_MANAGE not in role.permissions:
            await self._keep_an_owner(member)
        if role.id == member.role_id:
            return MemberDTO.from_orm(member)
        member.role_id = role.id
        member.role = role
        version = await self._access.record_change(project_id)
        await self._uow.outbox.add(
            ProjectEvents.membership_changed(
                "member.role_changed",
                project_id,
                user_id,
                version,
                current_user.user_id,
                role_key=role.key,
            )
        )
        await self._uow.commit()
        await self._access.publish(project_id, user_id)
        log.info(
            "Роль участника изменена",
            extra={
                "event": "member.role_changed",
                "project_id": str(project_id),
                "member_id": str(user_id),
                "role": role.key,
            },
        )
        return MemberDTO.from_orm(member)

    async def remove(self, current_user: CurrentUser, project_id: UUID, user_id: UUID) -> None:
        """Исключает участника; свой id — выход из проекта, для него права не нужны."""
        leaving = user_id == current_user.user_id
        if leaving:
            granter = await self._access.member_permissions(project_id, current_user)
        else:
            granter = await self._access.require(project_id, current_user, Permission.MEMBER_MANAGE)
        member = await self._get_member(project_id, user_id)
        if not leaving:
            self._access.require_grantable(granter, member.role.permissions, member.role.key)
        await self._keep_an_owner(member)
        await self._uow.memberships.delete(member)
        version = await self._access.record_change(project_id)
        await self._uow.outbox.add(
            ProjectEvents.membership_changed(
                "member.removed", project_id, user_id, version, current_user.user_id
            )
        )
        await self._uow.commit()
        await self._access.publish(project_id, user_id)
        log.info(
            "Участник вышел из проекта" if leaving else "Участник исключён из проекта",
            extra={
                "event": "member.left" if leaving else "member.removed",
                "project_id": str(project_id),
                "member_id": str(user_id),
            },
        )

    async def my_permissions(
        self, current_user: CurrentUser, project_id: UUID
    ) -> tuple[str, frozenset[str], int]:
        await self._access.require(project_id, current_user, Permission.PROJECT_READ)
        member = await self._uow.memberships.get(project_id, current_user.user_id)
        if member is None:
            raise MemberNotFoundError(
                {"project_id": str(project_id), "member_id": str(current_user.user_id)}
            )
        from src.core.db.models.project import Project

        project = await self._uow._session.get(Project, project_id)
        if project is None:
            raise MemberNotFoundError({"project_id": str(project_id)})
        return member.role.key, frozenset(member.role.permissions), project.acl_version

    async def transfer(
        self, current_user: CurrentUser, project_id: UUID, new_owner_user_id: UUID
    ) -> None:
        await self._access.require(project_id, current_user, Permission.OWNERSHIP_MANAGE)
        if new_owner_user_id == current_user.user_id:
            raise OwnRoleChangeError({"project_id": str(project_id)})
        new_member = await self._uow.memberships.get_for_update(project_id, new_owner_user_id)
        if new_member is None:
            raise MemberNotFoundError(
                {"project_id": str(project_id), "member_id": str(new_owner_user_id)}
            )
        old_member = await self._uow.memberships.get_for_update(project_id, current_user.user_id)
        if old_member is None:
            raise MemberNotFoundError(
                {"project_id": str(project_id), "member_id": str(current_user.user_id)}
            )
        project = await self._uow.projects.get(project_id)
        if project is None:
            raise MemberNotFoundError({"project_id": str(project_id)})
        roles = await self._uow.roles.list_all()
        owner_role = next(r for r in roles if r.key == BuiltinRole.OWNER)
        admin_role = next(r for r in roles if r.key == BuiltinRole.ADMIN)
        new_member.role_id = owner_role.id
        old_member.role_id = admin_role.id
        version = await self._access.record_change(project_id)
        await self._uow.outbox.add(
            ProjectEvents.membership_changed(
                "member.role_changed", project_id, new_owner_user_id, version, current_user.user_id
            )
        )
        await self._uow.outbox.add(
            ProjectEvents.membership_changed(
                "member.role_changed",
                project_id,
                current_user.user_id,
                version,
                current_user.user_id,
            )
        )
        await self._uow.commit()
        await self._access.publish(project_id, new_owner_user_id)
        await self._access.publish(project_id, current_user.user_id)
        await self._notify_new_owner(current_user, project, new_owner_user_id)
        log.info(
            "Владение передано",
            extra={"event": "project.transferred", "project_id": str(project_id)},
        )

    async def _notify_new_owner(
        self, current_user: CurrentUser, project: Project, new_owner_user_id: UUID
    ) -> None:
        try:
            profiles = await self._users.get_profiles(
                current_user.access_token, {new_owner_user_id, current_user.user_id}
            )
            new_owner = profiles.get(new_owner_user_id)
            previous = profiles.get(current_user.user_id)
            if new_owner is None:
                return
            await self._email.send(
                EmailLetter(
                    template=EmailTemplate.OWNER_TRANSFERRED,
                    to=new_owner.email,
                    params={
                        "project_name": project.name,
                        "previous_owner_name": (
                            previous.display_name or previous.username
                            if previous
                            else "Участник AIIP"
                        ),
                    },
                    ttl_seconds=cfg.invitations.letter_ttl_seconds,
                )
            )
        except IntegrationError as exc:
            log.warning(
                "Письмо о передаче владения не поставлено",
                extra={
                    "event": "project.owner_transfer_letter_failed",
                    "project_id": str(project.id),
                    "error": ErrorReport.from_exception(exc).to_log(),
                },
            )

    async def _get_member(self, project_id: UUID, user_id: UUID) -> Membership:
        member = await self._uow.memberships.get_for_update(project_id, user_id)
        if member is None:
            raise MemberNotFoundError({"project_id": str(project_id), "member_id": str(user_id)})
        return member

    async def _keep_an_owner(self, member: Membership) -> None:
        if Permission.OWNERSHIP_MANAGE not in member.role.permissions:
            return
        owners = await self._uow.memberships.lock_holders(
            member.project_id, Permission.OWNERSHIP_MANAGE
        )
        if set(owners) <= {member.user_id}:
            raise LastOwnerError({"project_id": str(member.project_id)})
