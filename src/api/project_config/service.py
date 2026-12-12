from datetime import UTC, datetime
from uuid import UUID, uuid7

from aiip_kit import errors as kit
from aiip_kit.messaging.message import Actor, MessageV1
from aiip_kit.service_auth.verifier import ServiceTokenVerifier

from src.api.exc.project_config import (
    AlertRuleNotFoundError,
    ProjectConfigNotFoundError,
    RuleEnvironmentInvalidError,
)
from src.api.project_config.snapshot_payload import (
    AlertRule,
    AlertRuleWrite,
    Budgets,
    CatalogService,
    ProjectConfigSnapshotPayload,
)
from src.core.access.acl import ACTIVE_LIFECYCLE_VERSION
from src.core.access.exc import ProjectNotFoundError
from src.core.access.service import ProjectAccess
from src.core.db.enums import Permission
from src.core.db.models.project_config_snapshot import ProjectConfigSnapshot
from src.core.db.uow import UnitOfWork
from src.core.security.dto import CurrentUser
from src.core.security.exc import NotAuthenticatedError, ServiceScopeDeniedError


class ProjectConfigService:
    def __init__(
        self, uow: UnitOfWork, access: ProjectAccess, verifier: ServiceTokenVerifier
    ) -> None:
        self.uow = uow
        self._access = access
        self._verifier = verifier

    async def get(self, user: CurrentUser, project_id: UUID) -> ProjectConfigSnapshotPayload:
        await self._access.require(project_id, user, Permission.PROJECT_READ)
        return await self._latest(project_id)

    async def snapshot(
        self, authorization: str | None, project_id: UUID, version: int
    ) -> ProjectConfigSnapshotPayload:
        scope = "projects.config.read"
        try:
            await self._verifier.verify(authorization, scope)
        except kit.NotAuthenticatedError as exc:
            raise NotAuthenticatedError({"reason": "service_token"}) from exc
        except kit.PermissionDeniedError as exc:
            raise ServiceScopeDeniedError({"scope": scope}) from exc
        row = await self.uow.config.get_by_id((project_id, version))
        if row is None:
            raise ProjectConfigNotFoundError
        return ProjectConfigSnapshotPayload.model_validate(row.payload)

    async def get_rule(self, user: CurrentUser, project_id: UUID, rule_id: UUID) -> AlertRule:
        configuration = await self.get(user, project_id)
        return configuration.rules[self._rule_index(configuration, rule_id)]

    async def create_rule(
        self, user: CurrentUser, project_id: UUID, body: AlertRuleWrite
    ) -> AlertRule:
        configuration = await self._lock_for_update(user, project_id)
        await self._check_environment(project_id, body.environment_id)
        now = datetime.now(UTC)
        rule = AlertRule(
            **body.model_dump(),
            id=uuid7(),
            project_id=project_id,
            created_at=now,
            updated_at=now,
        )
        configuration.rules.append(rule)
        await self._publish(configuration, user)
        return rule

    async def update_rule(
        self, user: CurrentUser, project_id: UUID, rule_id: UUID, changes: dict[str, object]
    ) -> AlertRule:
        configuration = await self._lock_for_update(user, project_id)
        index = self._rule_index(configuration, rule_id)
        previous = configuration.rules[index]
        rule = AlertRule.model_validate({**previous.model_dump(), **changes})
        if rule == previous:
            return previous
        await self._check_environment(project_id, rule.environment_id)
        rule.updated_at = datetime.now(UTC)
        configuration.rules[index] = rule
        await self._publish(configuration, user)
        return rule

    async def delete_rule(self, user: CurrentUser, project_id: UUID, rule_id: UUID) -> None:
        configuration = await self._lock_for_update(user, project_id)
        del configuration.rules[self._rule_index(configuration, rule_id)]
        await self._publish(configuration, user)

    async def set_budgets(self, user: CurrentUser, project_id: UUID, budgets: Budgets) -> Budgets:
        configuration = await self._lock_for_update(user, project_id)
        if budgets != configuration.budgets:
            configuration.budgets = budgets
            await self._publish(configuration, user)
        return budgets

    async def lock_catalog(self, user: CurrentUser, project_id: UUID) -> None:
        await self._lock_for_update(user, project_id)

    async def commit_catalog(self, user: CurrentUser, project_id: UUID) -> None:
        configuration = await self._latest(project_id)
        services = await self._catalog(project_id)
        if configuration.services != services:
            await self._publish(configuration, user, services=services)
            await self._emit_catalog_changed(configuration, user)
        else:
            await self._emit_catalog_changed(configuration, user)

    async def catalog_changed(self, user: CurrentUser, project_id: UUID) -> None:
        configuration = await self._latest(project_id)
        await self._emit_catalog_changed(configuration, user)

    async def _emit_catalog_changed(
        self, configuration: ProjectConfigSnapshotPayload, user: CurrentUser
    ) -> None:
        project_id = configuration.project_id
        await self.uow.outbox.add(
            MessageV1.event(
                "catalog.changed",
                "projects",
                {"project_id": str(project_id), "config_version": configuration.version},
                project_id=project_id,
                lifecycle_version=ACTIVE_LIFECYCLE_VERSION,
                aggregate_type="project_catalog",
                aggregate_id=project_id,
                aggregate_version=configuration.version,
                actor=Actor(kind="user", id=str(user.user_id)),
            )
        )
        await self.uow.commit()

    async def _latest(self, project_id: UUID) -> ProjectConfigSnapshotPayload:
        row = await self.uow.config.latest(project_id)
        if row is None:
            return ProjectConfigSnapshotPayload(project_id=project_id, version=0)
        return ProjectConfigSnapshotPayload.model_validate(row.payload)

    async def _lock_for_update(
        self, user: CurrentUser, project_id: UUID
    ) -> ProjectConfigSnapshotPayload:
        await self._access.require(project_id, user, Permission.PROJECT_MANAGE)
        if await self.uow.projects.get_for_update(project_id) is None:
            raise ProjectNotFoundError({"project_id": str(project_id)})
        return await self._latest(project_id)

    async def _check_environment(self, project_id: UUID, environment_id: UUID | None) -> None:
        if environment_id is None:
            return
        environment = await self.uow.environments.get_by_id(environment_id)
        if environment is None or environment.project_id != project_id:
            raise RuleEnvironmentInvalidError

    @staticmethod
    def _rule_index(configuration: ProjectConfigSnapshotPayload, rule_id: UUID) -> int:
        for index, rule in enumerate(configuration.rules):
            if rule.id == rule_id:
                return index
        raise AlertRuleNotFoundError

    async def _catalog(self, project_id: UUID) -> list[CatalogService]:
        return [
            CatalogService(id=id_, external_names=external_names)
            for id_, external_names in await self.uow.services.catalog_entries(project_id)
        ]

    async def _publish(
        self,
        configuration: ProjectConfigSnapshotPayload,
        user: CurrentUser,
        *,
        services: list[CatalogService] | None = None,
    ) -> None:
        configuration.version += 1
        project_id = configuration.project_id
        configuration.services = await self._catalog(project_id) if services is None else services
        self.uow.config.add(
            ProjectConfigSnapshot(
                project_id=project_id,
                version=configuration.version,
                payload=configuration.model_dump(mode="json"),
            )
        )
        await self.uow.outbox.add(
            MessageV1.event(
                "config.changed",
                "projects",
                {"project_id": str(project_id), "config_version": configuration.version},
                project_id=project_id,
                lifecycle_version=ACTIVE_LIFECYCLE_VERSION,
                aggregate_type="project_config",
                aggregate_id=project_id,
                aggregate_version=configuration.version,
                actor=Actor(kind="user", id=str(user.user_id)),
            )
        )
        await self.uow.commit()
