import asyncio

import pytest
from httpx import AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.db.db import engine
from src.core.db.enums import BuiltinRole
from src.core.db.models import Environment
from tests.integration.conftest import SignIn
from tests.integration.projects.test_projects import create_project
from tests.integration.projects.test_services import create_environment
from tests.support.members import add_member


@pytest.mark.case(id="ENV-004")
async def test_patch_after_concurrent_delete(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    env = await create_environment(client, owner.headers, project["id"], "prod")
    url = f"/api/v1/environments/{env['id']}"
    row = await db.get(Environment, env["id"], with_for_update=True)
    assert row is not None
    await db.delete(row)
    await db.flush()
    writing = asyncio.Event()

    def observe(_conn: object, _cursor: object, statement: str, *args: object) -> None:
        if statement.startswith("UPDATE environments") or (
            "FROM environments" in statement and "FOR UPDATE" in statement
        ):
            writing.set()

    event.listen(engine.sync_engine, "before_cursor_execute", observe)
    try:
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            pending = group.create_task(
                client.patch(url, headers=owner.headers, json={"name": "new"})
            )
            await writing.wait()
            await db.commit()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", observe)
    assert pending.result().status_code == 404
    assert pending.result().json()["error"]["code"] == "environment.not_found"
    assert await db.get(Environment, env["id"]) is None


@pytest.mark.case(id="ENV-001")
async def test_manager_creates_lists_and_updates_environments(
    client: AsyncClient, sign_in: SignIn
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    base = f"/api/v1/projects/{project['id']}/environments"

    created = await client.post(
        base,
        json={"name": "Production", "slug": "prod", "is_production": True},
        headers=owner.headers,
    )
    updated = await client.patch(
        f"/api/v1/environments/{created.json()['id']}",
        json={"name": "Prod"},
        headers=owner.headers,
    )
    listed = await client.get(base, headers=owner.headers)

    assert created.status_code == 201
    assert updated.json()["name"] == "Prod"
    assert updated.json()["slug"] == "prod"
    assert updated.json()["is_production"] is True
    assert listed.json() == {
        "items": [updated.json()],
        "page": 1,
        "per_page": 50,
        "total": 1,
        "pages": 1,
    }


@pytest.mark.case(id="ENV-002")
async def test_environment_slug_is_unique_in_project(client: AsyncClient, sign_in: SignIn) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    base = f"/api/v1/projects/{project['id']}/environments"
    await client.post(base, json={"name": "Stage", "slug": "stage"}, headers=owner.headers)

    response = await client.post(
        base, json={"name": "Stage 2", "slug": "stage"}, headers=owner.headers
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "environment.slug_taken"


@pytest.mark.case(id="ENV-003")
async def test_environment_rights_follow_project_membership(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner, viewer, stranger = await sign_in(), await sign_in(), await sign_in()
    project = await create_project(client, owner.headers, "shop")
    await add_member(db, project["id"], viewer.user_id, BuiltinRole.VIEWER)
    base = f"/api/v1/projects/{project['id']}/environments"
    environment = (
        await client.post(base, json={"name": "Dev", "slug": "dev"}, headers=owner.headers)
    ).json()
    change = {"name": "Dev", "slug": "development"}

    viewer_create = await client.post(base, json=change, headers=viewer.headers)
    viewer_list = await client.get(base, headers=viewer.headers)
    stranger_update = await client.patch(
        f"/api/v1/environments/{environment['id']}", json=change, headers=stranger.headers
    )

    assert viewer_create.status_code == 403
    assert viewer_list.status_code == 200
    assert stranger_update.status_code == 404
    assert stranger_update.json()["error"]["code"] == "environment.not_found"
