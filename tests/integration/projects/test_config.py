from unittest.mock import patch
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.catalog_references import CatalogReferences
from src.core.db.enums import BuiltinRole
from src.core.db.models import outbox
from src.core.security.dto import CurrentUser
from tests.integration.conftest import SignIn
from tests.integration.projects.test_projects import create_project
from tests.integration.projects.test_services import create_environment, create_service
from tests.support.members import add_member
from tests.support.tokens import issue_service_token
from tests.support.users import UsersDirectory


@pytest.mark.case(id="PROJECTS-CONFIG-001")
async def test_project_configuration_publishes_immutable_versions(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    public = f"/api/v1/projects/{project['id']}"
    internal = f"/internal/v1/projects/{project['id']}/config"
    first = await client.get(f"{public}/config", headers=owner.headers)
    assert first.status_code == 200
    assert first.json()["version"] == 0

    environment = await create_environment(client, owner.headers, project["id"], "prod")
    environment_url = f"/api/v1/environments/{environment['id']}"
    new = await client.post(
        f"{public}/alert-rules",
        headers=owner.headers,
        json={
            "name": "High severity",
            "environment_id": environment["id"],
            "match": {"labels": {"service": "checkout"}, "severity_at_least": "high"},
            "correlation": {"keys": ["service"], "window_seconds": 600},
            "autostart": {"enabled": True, "cooldown_seconds": 60, "min_severity": "high"},
            "priority": 10,
        },
    )
    assert new.status_code == 201, new.text
    rule_url = f"{public}/alert-rules/{new.json()['id']}"
    changed = await client.patch(rule_url, headers=owner.headers, json={"priority": 5})
    assert changed.status_code == 200, changed.text
    assert changed.json()["priority"] == 5
    same = await client.patch(rule_url, headers=owner.headers, json={"priority": 5})
    assert same.status_code == 200
    budgets = await client.put(
        f"{public}/budgets",
        headers=owner.headers,
        json={"agent_budget": {"max_steps": 4}, "max_investigations_per_day": 3},
    )
    assert budgets.status_code == 200
    blocked = await client.delete(environment_url, headers=owner.headers)
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "environment.has_rules"
    removed = await client.delete(rule_url, headers=owner.headers)
    assert (await client.delete(environment_url, headers=owner.headers)).status_code == 204
    assert removed.status_code == 204
    assert (await client.get(rule_url, headers=owner.headers)).status_code == 404

    assert (
        await client.get(internal, params={"version": 1}, headers=owner.headers)
    ).status_code == (401)
    token = issue_service_token("incidents", "projects", ["projects.config.read"])
    headers = {"Authorization": f"Bearer {token}"}
    original = await client.get(internal, params={"version": 1}, headers=headers)
    assert original.status_code == 200, original.text
    assert original.json()["rules"] == [new.json()]
    updated = await client.get(internal, params={"version": 4}, headers=headers)
    assert updated.json()["rules"] == []
    assert updated.json()["budgets"]["agent_budget"]["max_steps"] == 4
    changed_events = await db.scalars(
        select(outbox.c.body).where(outbox.c.body["type"].astext == "config.changed")
    )
    assert sorted(event["data"]["config_version"] for event in changed_events) == [1, 2, 3, 4]


@pytest.mark.case(id="CATALOG-007")
async def test_delete_service_commits_catalog_and_config_event(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession, users: UsersDirectory
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    pid = project["id"]
    env = await create_environment(client, owner.headers, pid, "prod")
    service = await create_service(client, owner.headers, pid, env["id"], "worker")
    blocked = await client.delete(f"/api/v1/environments/{env['id']}", headers=owner.headers)
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "environment.has_services"
    url = f"/api/v1/services/{service['id']}"
    validate = f"/internal/v1/projects/{pid}/catalog/validate"
    for kind, target in (("service", service["id"]), ("environment", env["id"])):
        payload = {"kind": kind, "ids": [target]}
        assert (await client.post(validate, json=payload, headers=owner.headers)).status_code == 204
        assert (await client.post(validate, json=payload)).status_code == 401
    config = f"/api/v1/projects/{pid}/config"
    renamed = await client.patch(url, headers=owner.headers, json={"name": "jobs"})
    assert renamed.status_code == 200
    assert (await client.get(url, headers=owner.headers)).json()["name"] == "jobs"
    assert (await client.get(config, headers=owner.headers)).json()["version"] == 1
    users.references.append({"service_ids": [service["id"]]})
    linked = await client.delete(url, headers=owner.headers)
    assert linked.status_code == 409 and linked.json()["error"]["code"] == "service.has_links"
    users.references.clear()
    users.available = False
    assert (await client.delete(url, headers=owner.headers)).status_code == 503
    users.available = True
    assert (await client.get(config, headers=owner.headers)).json()["version"] == 1
    assert (await client.delete(url, headers=owner.headers)).status_code == 204
    absent = await client.post(
        validate, json={"kind": "service", "ids": [service["id"]]}, headers=owner.headers
    )
    assert absent.status_code == 404
    users.references.append({"environment_id": env["id"]})
    blocked = await client.delete(f"/api/v1/environments/{env['id']}", headers=owner.headers)
    assert (
        blocked.status_code == 409
        and blocked.json()["error"]["code"] == "environment.has_integrations"
    )
    assert (await client.get(url, headers=owner.headers)).status_code == 404
    snapshot = (await client.get(config, headers=owner.headers)).json()
    assert snapshot["services"] == []
    assert snapshot["version"] == 2
    events = await db.scalars(
        select(outbox.c.body).where(outbox.c.body["type"].astext == "config.changed")
    )
    assert sorted(event["data"]["config_version"] for event in events) == [1, 2]


@pytest.mark.case(id="CATALOG-008")
async def test_validation_after_reference_check_invalidates_delete(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner = await sign_in()
    pid = (await create_project(client, owner.headers, "shop"))["id"]
    env = await create_environment(client, owner.headers, pid, "prod")
    service = await create_service(client, owner.headers, pid, env["id"], "worker")
    validate = f"/internal/v1/projects/{pid}/catalog/validate"
    viewer = await sign_in()
    body = {"kind": "service", "ids": [service["id"]]}
    assert (await client.post(validate, json=body, headers=viewer.headers)).status_code == 404
    await add_member(db, pid, viewer.user_id, BuiltinRole.VIEWER)

    async def check(kind: str, target: str, method: str) -> None:
        url = f"/api/v1/{kind}s/{target}"
        assert (await client.delete(url, headers=viewer.headers)).status_code == 403
        payload = {"kind": kind, "ids": [target]}
        original = getattr(CatalogReferences, method)

        async def interleave(
            refs: CatalogReferences, user: CurrentUser, project: UUID, uid: UUID
        ) -> bool:
            assert not await original(refs, user, project, uid)
            response = await client.post(validate, json=payload, headers=viewer.headers)
            assert response.status_code == 204
            return False

        with patch.object(CatalogReferences, method, interleave):
            stale = await client.delete(url, headers=owner.headers)
        assert stale.status_code == 503
        assert stale.json()["error"]["code"] == "catalog.references_unavailable"
        assert (await client.post(validate, json=payload, headers=owner.headers)).status_code == 204
        assert (await client.delete(url, headers=owner.headers)).status_code == 204
        assert (await client.post(validate, json=payload, headers=owner.headers)).status_code == 404

    await check("service", service["id"], "has_links")
    await check("environment", env["id"], "has_connector")
