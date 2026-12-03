import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.db.models import outbox
from tests.integration.conftest import SignIn
from tests.integration.projects.test_projects import create_project
from tests.support.tokens import issue_service_token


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

    new = await client.post(
        f"{public}/alert-rules",
        headers=owner.headers,
        json={
            "name": "High severity",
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
    removed = await client.delete(rule_url, headers=owner.headers)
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
