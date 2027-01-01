import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from src.api.exc.invitations import (
    AlreadyMemberError,
    InvitationGoneError,
    InvitationNotFoundError,
    InvitationOwnerTransferRequiredError,
    InvitationPendingError,
    InvitationRoleInvalidError,
    InviteeInvalidError,
)
from src.core.access.service import ProjectAccess
from src.core.config import cfg
from src.core.db.dto.invitation import InvitationDTO
from src.core.db.dto.project import ProjectDTO
from src.core.db.dto.role import RoleDTO
from src.core.db.enums import BuiltinRole, InvitationStatus, Permission
from src.core.db.exc import IntegrityViolationError
from src.core.db.models.invitation import Invitation
from src.core.db.models.membership import Membership
from src.core.db.uow import UnitOfWork
from src.core.email.dto import EmailLetter
from src.core.email.enums import EmailTemplate
from src.core.email.outbox import letter_outbox_entry
from src.core.project_events import ProjectEvents
from src.core.security.dto import CurrentUser
from src.core.users.service import UsersService

log = logging.getLogger(__name__)


class InvitationService:
    """Приглашения в проект: зовут зарегистрированного пользователя по id, он принимает сам.

    Приглашение — запись в БД, письмо — только уведомление: оно ставится после
    commit, и его сбой приглашение не отменяет, оно видно во входящих в интерфейсе.
    Ответ на приглашение идемпотентен: повторное «принять» или «отклонить» не
    меняет исход.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        access: ProjectAccess,
        users: UsersService,
    ) -> None:
        self.uow = uow
        self._access = access
        self._users = users

    async def invite(
        self, current_user: CurrentUser, project_id: UUID, user_id: UUID, role_key: str
    ) -> InvitationDTO:
        granter = await self._access.require(project_id, current_user, Permission.MEMBER_MANAGE)
        role = await self.uow.roles.get_by_key(role_key)
        if role is None:
            raise InvitationRoleInvalidError({"role": role_key}, {"role": role_key})
        self._access.require_grantable(granter, role.permissions, role.key)
        if role.key == BuiltinRole.OWNER:
            raise InvitationOwnerTransferRequiredError({"role": role_key}, {"role": role_key})
        await self._require_non_member(project_id, user_id)
        role_dto = RoleDTO.from_orm(role)
        await self.uow.rollback()

        profiles = await self._users.get_profiles(
            current_user.access_token, {user_id, current_user.user_id}
        )
        if (invitee := profiles.get(user_id)) is None:
            raise InviteeInvalidError({"user_id": str(user_id)}, {"user_id": str(user_id)})

        project, granter = await self._access.lock_for_write(
            project_id, current_user, Permission.MEMBER_MANAGE
        )
        self._access.require_grantable(granter, role_dto.permissions, role_dto.key)
        project_dto = ProjectDTO.from_orm(project)
        now = datetime.now(UTC)
        await self._expire_stale(project_id, user_id, now)
        invitation = Invitation(
            project_id=project_id,
            user_id=user_id,
            role_id=role_dto.id,
            invited_by=current_user.user_id,
            status=InvitationStatus.PENDING,
            expires_at=now + timedelta(days=cfg.invitations.ttl_days),
        )
        self.uow.invitations.add(invitation)
        try:
            await self.uow.flush()
        except IntegrityViolationError as exc:
            if exc.constraint != "uq_invitations_project_id_user_id_pending":
                raise
            raise InvitationPendingError(
                {"project_id": str(project_id), "user_id": str(user_id)}
            ) from exc
        # Пока ждали users или уникальный индекс, прежнее приглашение могли
        # принять. Теперь место pending занято до commit, проверяем свежий снимок.
        await self._require_non_member(project_id, user_id)
        await self.uow.outbox.add(ProjectEvents.invitation_created(invitation, role_dto.key))
        inviter = profiles.get(current_user.user_id)
        inviter_name = (inviter.display_name or inviter.username) if inviter else "Участник AIIP"
        message, destination = letter_outbox_entry(
            EmailLetter(
                template=EmailTemplate.INVITATION,
                to=invitee.email,
                params={
                    "inviter_name": inviter_name,
                    "project_name": project_dto.name,
                    "role_name": role_dto.name,
                    "accept_url": cfg.invitations.accept_url,
                    "expires_in_days": cfg.invitations.ttl_days,
                },
                ttl_seconds=cfg.invitations.letter_ttl_seconds,
            ),
            project_id=project_id,
            actor_id=current_user.user_id,
        )
        await self.uow.outbox.add(message, destination)
        await self.uow.commit()
        result = InvitationDTO(
            id=invitation.id,
            project=project_dto,
            user_id=user_id,
            role=role_dto,
            invited_by=invitation.invited_by,
            status=invitation.status,
            created_at=invitation.created_at,
            expires_at=invitation.expires_at,
            responded_at=None,
        )
        log.info(
            "Пользователь приглашён в проект",
            extra={
                "event": "invitation.created",
                "project_id": str(project_id),
                "invitation_id": str(invitation.id),
                "invitee_id": str(user_id),
                "role": role_dto.key,
            },
        )
        return result

    async def list_for_project(
        self, current_user: CurrentUser, project_id: UUID
    ) -> tuple[InvitationDTO, ...]:
        await self._access.require(project_id, current_user, Permission.MEMBER_MANAGE)
        rows = await self.uow.invitations.list_pending_for_project(project_id, datetime.now(UTC))
        return tuple(InvitationDTO.from_orm(row) for row in rows)

    async def revoke(
        self, current_user: CurrentUser, project_id: UUID, invitation_id: UUID
    ) -> None:
        """Отзывает ждущее приглашение; приглашение с ответом не меняется."""
        await self._access.require(project_id, current_user, Permission.MEMBER_MANAGE)
        await self._access.lock_for_write(project_id, current_user, Permission.MEMBER_MANAGE)
        invitation = await self.uow.invitations.get_in_project_for_update(project_id, invitation_id)
        if invitation is None:
            raise InvitationNotFoundError({"invitation_id": str(invitation_id)})
        if invitation.status != InvitationStatus.PENDING:
            return
        invitation.status = InvitationStatus.REVOKED
        invitation.responded_at = datetime.now(UTC)
        await self.uow.commit()
        log.info(
            "Приглашение отозвано",
            extra={
                "event": "invitation.revoked",
                "project_id": str(project_id),
                "invitation_id": str(invitation_id),
            },
        )

    async def list_mine(self, current_user: CurrentUser) -> tuple[InvitationDTO, ...]:
        rows = await self.uow.invitations.list_pending_for_user(
            current_user.user_id, datetime.now(UTC)
        )
        return tuple(InvitationDTO.from_orm(row) for row in rows)

    async def accept(self, current_user: CurrentUser, invitation_id: UUID) -> InvitationDTO:
        """Делает пользователя участником с ролью приглашения.

        Уже участник остаётся со своей ролью: приглашение не повышает и не понижает.
        """
        if not await self.uow.invitations.lock_project_for_accept(
            invitation_id, current_user.user_id
        ):
            raise InvitationNotFoundError({"invitation_id": str(invitation_id)})
        invitation = await self._answerable(current_user, invitation_id, InvitationStatus.ACCEPTED)
        if invitation.status == InvitationStatus.PENDING:
            # После ожидания блокировки новый снимок видит уже начатое удаление.
            acl = await self.uow.projects.get_acl(invitation.project_id, invitation.user_id)
            if acl is None or acl.deletion_version is not None:
                raise InvitationNotFoundError({"invitation_id": str(invitation_id)})
            if acl.role_key is None:
                self.uow.memberships.add(
                    Membership(
                        project_id=invitation.project_id,
                        user_id=invitation.user_id,
                        role_id=invitation.role_id,
                    )
                )
                version = await self._access.record_change(invitation.project_id)
                await self.uow.outbox.add(
                    ProjectEvents.membership_changed(
                        "member.added",
                        invitation.project_id,
                        invitation.user_id,
                        version,
                        current_user.user_id,
                        role_key=invitation.role.key,
                    )
                )
            invitation.status = InvitationStatus.ACCEPTED
            invitation.responded_at = datetime.now(UTC)
            await self.uow.commit()
            if acl.role_key is None:
                await self._access.publish(invitation.project_id, invitation.user_id)
            log.info(
                "Приглашение принято",
                extra={
                    "event": "invitation.accepted",
                    "project_id": str(invitation.project_id),
                    "invitation_id": str(invitation.id),
                },
            )
        return InvitationDTO.from_orm(invitation)

    async def decline(self, current_user: CurrentUser, invitation_id: UUID) -> None:
        invitation = await self._answerable(current_user, invitation_id, InvitationStatus.DECLINED)
        if invitation.status == InvitationStatus.PENDING:
            invitation.status = InvitationStatus.DECLINED
            invitation.responded_at = datetime.now(UTC)
            await self.uow.commit()
            log.info(
                "Приглашение отклонено",
                extra={
                    "event": "invitation.declined",
                    "project_id": str(invitation.project_id),
                    "invitation_id": str(invitation.id),
                },
            )

    async def _answerable(
        self, current_user: CurrentUser, invitation_id: UUID, answer: InvitationStatus
    ) -> Invitation:
        """Приглашение текущему пользователю, на которое можно дать `answer`.

        Ждущее или уже с этим же ответом — повтор безопасен; иначе 410.
        """
        invitation = await self.uow.invitations.get_for_update(invitation_id)
        if invitation is None or invitation.user_id != current_user.user_id:
            raise InvitationNotFoundError({"invitation_id": str(invitation_id)})
        status = invitation.status
        if status == answer:
            return invitation
        if status == InvitationStatus.PENDING and invitation.expires_at <= datetime.now(UTC):
            status = InvitationStatus.EXPIRED
            # Accept уже держит проект. После начала удаления возвращаем 410 без записи.
            if answer != InvitationStatus.ACCEPTED or (
                await self.uow.deletions.get_by_id(invitation.project_id) is None
            ):
                invitation.status = status
                await self.uow.commit()
        if status != InvitationStatus.PENDING:
            raise InvitationGoneError({"invitation_id": str(invitation_id), "status": status.value})
        return invitation

    async def _require_non_member(self, project_id: UUID, user_id: UUID) -> None:
        if await self.uow.memberships.get_by_id((project_id, user_id)) is not None:
            raise AlreadyMemberError({"project_id": str(project_id), "user_id": str(user_id)})

    async def _expire_stale(self, project_id: UUID, user_id: UUID, now: datetime) -> None:
        """Истёкшее ждущее приглашение помечается: иначе оно занимает место нового."""
        pending = await self.uow.invitations.get_pending_for_update(project_id, user_id)
        if pending is not None and pending.expires_at <= now:
            pending.status = InvitationStatus.EXPIRED
