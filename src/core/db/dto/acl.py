from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class RecipientsDTO:
    acl_version: int
    user_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class AclEntryDTO:
    """Доступ пользователя к проекту из БД: роль и её права; не участник — роль `None`."""

    acl_version: int
    role_key: str | None
    role_version: int | None
    permissions: tuple[str, ...]
    deletion_version: int | None
