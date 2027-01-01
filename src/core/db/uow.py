from typing import NewType

from aiip_kit.catalog_guards import CatalogGuards
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction

from src.core.db.models import catalog_guards
from src.core.db.repositories.api_token import ApiTokenRepository
from src.core.db.repositories.avatar import AvatarRepository
from src.core.db.repositories.catalog import (
    ServiceDependencyRepository,
    ServiceHealthRepository,
    TopologyRepository,
)
from src.core.db.repositories.deployment import DeploymentRepository
from src.core.db.repositories.deployment_receipt import DeploymentReceiptRepository
from src.core.db.repositories.environment import EnvironmentRepository
from src.core.db.repositories.inbox import InboxRepository
from src.core.db.repositories.invitation import InvitationRepository
from src.core.db.repositories.membership import MembershipRepository
from src.core.db.repositories.monitored_service import MonitoredServiceRepository
from src.core.db.repositories.outbox import OutboxRepository
from src.core.db.repositories.project import ProjectRepository
from src.core.db.repositories.project_config import ProjectConfigRepository
from src.core.db.repositories.project_deletion import ProjectDeletionRepository
from src.core.db.repositories.role import RoleRepository


class UnitOfWork:
    projects: ProjectRepository
    config: ProjectConfigRepository
    deletions: ProjectDeletionRepository
    roles: RoleRepository
    memberships: MembershipRepository
    environments: EnvironmentRepository
    services: MonitoredServiceRepository
    api_tokens: ApiTokenRepository
    invitations: InvitationRepository
    deployments: DeploymentRepository
    receipts: DeploymentReceiptRepository
    dependencies: ServiceDependencyRepository
    topology: TopologyRepository
    health: ServiceHealthRepository
    inbox: InboxRepository
    outbox: OutboxRepository

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self.avatars = AvatarRepository(session)
        self.catalog_guards = CatalogGuards(session, catalog_guards)
        self.projects = ProjectRepository(self._session)
        self.config = ProjectConfigRepository(self._session)
        self.deletions = ProjectDeletionRepository(self._session)
        self.roles = RoleRepository(self._session)
        self.memberships = MembershipRepository(self._session)
        self.environments = EnvironmentRepository(self._session)
        self.services = MonitoredServiceRepository(self._session)
        self.api_tokens = ApiTokenRepository(self._session)
        self.invitations = InvitationRepository(self._session)
        self.deployments = DeploymentRepository(self._session)
        self.receipts = DeploymentReceiptRepository(self._session)
        self.dependencies = ServiceDependencyRepository(self._session)
        self.topology = TopologyRepository(self._session)
        self.health = ServiceHealthRepository(self._session)
        self.inbox = InboxRepository(self._session)
        self.outbox = OutboxRepository(self._session)

    def read_before_access(self) -> AsyncSessionTransaction:
        """Короткое чтение до проверки прав. Не завершает чужую транзакцию.

        begin() отклоняет вложенный вызов. При выходе соединение вернётся в пул,
        а загруженные объекты останутся в сессии благодаря expire_on_commit=False.
        """
        return self._session.begin()

    async def ping(self) -> None:
        await self._session.execute(text("SELECT 1"))

    async def flush(self) -> None:
        await self._session.flush()

    async def commit(self) -> None:
        await self._session.commit()

    async def rollback(self) -> None:
        await self._session.rollback()


CacheUnitOfWork = NewType("CacheUnitOfWork", UnitOfWork)
