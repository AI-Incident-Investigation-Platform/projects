import asyncio
import json
from contextlib import AsyncExitStack
from uuid import uuid7

import pytest
from httpx import AsyncClient, Response
from redis.asyncio import Redis
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import cfg
from src.core.db.db import engine
from src.core.db.enums import BuiltinRole
from src.main import container
from tests.integration.conftest import SignIn
from tests.integration.projects.test_projects import create_project
from tests.integration.projects.test_services import create_environment, create_service
from tests.support.members import add_member
from tests.support.tokens import issue_access_token, issue_service_token

ACL_URL = "/internal/v1/acl"


@pytest.mark.case(id="ACL-007")
async def test_concurrent_misses_share_only_the_snapshot(
    client: AsyncClient, sign_in: SignIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    cache = await container.get(Redis)
    members = f"projects:members:{project['id']}"
    await cache.hdel(members, str(owner.user_id))
    url = f"/api/v1/projects/{project['id']}/environments"
    barrier = asyncio.Barrier(3)
    execute = cache.execute_command
    reads = 0

    async def synchronized(*args, **kwargs):
        result = await execute(*args, **kwargs)
        if isinstance(result, list) and result[:1] == [b"miss"]:
            await barrier.wait()
        return result

    def count_reads(conn, cursor, statement, parameters, context, executemany):
        nonlocal reads
        if "acl_version" in statement:
            reads += 1

    with monkeypatch.context() as patch:
        patch.setattr(cache, "execute_command", synchronized)
        event.listen(engine.sync_engine, "before_cursor_execute", count_reads)
        try:
            async with asyncio.timeout(5):
                responses = await asyncio.gather(
                    *(client.get(url, headers=owner.headers) for _ in range(3))
                )
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", count_reads)
    assert [response.status_code for response in responses] == [200, 200, 200]
    assert reads == 1
    await cache.delete(f"{cfg.auth.session_key_prefix}{owner.session_id}")
    assert (await client.get(url, headers=owner.headers)).status_code == 401


@pytest.mark.case(id="ACL-006")
async def test_acl_miss_with_one_free_connection(client: AsyncClient, sign_in: SignIn) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    environment = await create_environment(client, owner.headers, project["id"], "prod")
    service = await create_service(client, owner.headers, project["id"], environment["id"], "api")
    cache = await container.get(Redis)
    members = f"projects:members:{project['id']}"
    async with AsyncExitStack() as held:
        for _ in range(cfg.database.pool_size + cfg.database.pool_max_overflow - 1):
            await held.enter_async_context(engine.connect())

        await cache.hdel(members, str(owner.user_id))
        page = await client.get(f"/api/v1/projects/{project['id']}/services", headers=owner.headers)
        assert page.status_code == 200
        assert page.json()["items"][0]["id"] == service["id"]
        assert (await cached_member(project["id"], owner.user_id))["role_key"] == "owner"

        await cache.hdel(members, str(owner.user_id))
        url = f"/api/v1/services/{service['id']}"
        updated = await client.patch(url, headers=owner.headers, json={"description": "changed"})
        assert updated.status_code == 200
        assert (await client.get(url, headers=owner.headers)).json()["description"] == "changed"


@pytest.mark.case(id="ACL-005")
async def test_recipients(client: AsyncClient, sign_in: SignIn) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    url = f"{ACL_URL}/recipients"
    params = {"project_id": project["id"]}
    assert (await client.get(url, params=params)).status_code == 401
    other = await client.get(url, params=params, headers=service_headers(["projects.acl.read"]))
    assert other.status_code == 403
    token = issue_service_token("notifications", "projects", ["projects.acl.read"])
    headers = {"Authorization": f"Bearer {token}"}
    result = await client.get(url, params=params, headers=headers)
    assert result.headers["cache-control"] == "no-store"
    assert result.json() == {"acl_version": 1, "user_ids": [str(owner.user_id)]}
    missing = await client.get(url, params={"project_id": str(uuid7())}, headers=headers)
    assert missing.json() == {"acl_version": 0, "user_ids": []}


def service_headers(scopes: list[str], audience: str = "projects") -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_service_token('incidents', audience, scopes)}"}


async def get_acl(client: AsyncClient, project_id: object, user_id: object) -> Response:
    return await client.get(
        ACL_URL,
        params={"project_id": str(project_id), "user_id": str(user_id)},
        headers=service_headers(["projects.acl.read"]),
    )


async def cached_member(project_id: object, user_id: object) -> dict:
    raw = await (await container.get(Redis)).hget(f"projects:members:{project_id}", str(user_id))
    assert raw is not None
    value: dict = json.loads(raw)
    return value


@pytest.mark.case(id="ACL-001")
async def test_acl_requires_service_token_with_scope(client: AsyncClient) -> None:
    params = {"project_id": str(uuid7()), "user_id": str(uuid7())}

    anonymous = await client.get(ACL_URL, params=params)
    wrong_scope = await client.get(
        ACL_URL, params=params, headers=service_headers(["projects.tokens.read"])
    )
    foreign_audience = await client.get(
        ACL_URL, params=params, headers=service_headers(["projects.acl.read"], "incidents")
    )

    user_token = await client.get(
        ACL_URL,
        params=params,
        headers={"Authorization": f"Bearer {issue_access_token(uuid7(), uuid7())}"},
    )

    assert anonymous.status_code == foreign_audience.status_code == user_token.status_code == 401
    assert anonymous.json()["error"]["code"] == "security.not_authenticated"
    assert wrong_scope.status_code == 403
    assert wrong_scope.json()["error"]["code"] == "security.scope_denied"


@pytest.mark.case(id="ACL-002")
async def test_acl_snapshot_for_member_stranger_and_missing_project(
    client: AsyncClient, sign_in: SignIn
) -> None:
    owner, stranger = await sign_in(), await sign_in()
    project = await create_project(client, owner.headers, "shop")

    member = await get_acl(client, project["id"], owner.user_id)
    foreign = await get_acl(client, project["id"], stranger.user_id)
    missing = await get_acl(client, uuid7(), owner.user_id)

    assert member.status_code == 200
    assert member.headers["cache-control"] == "no-store"
    body = member.json()
    assert body["project_state"] == "active"
    assert body["member"] == {"role_key": "owner", "version": body["acl_version"]}
    assert body["role"]["key"] == "owner"
    assert {"project.delete", "ownership.manage"} <= set(body["role"]["permissions"])
    assert body["fresh_until_ms"] - body["observed_at_ms"] == 5000
    assert (await cached_member(project["id"], owner.user_id))["role_key"] == "owner"
    roles = await (await container.get(Redis)).hget(f"projects:roles:{project['id']}", "owner")
    assert roles is not None
    assert foreign.status_code == 200
    assert foreign.json()["member"] is None
    assert foreign.json()["role"] is None
    assert (await cached_member(project["id"], stranger.user_id))["deleted"] is True
    assert missing.status_code == 200
    assert missing.json()["project_state"] == "missing"


@pytest.mark.case(id="ACL-003")
async def test_removed_member_loses_access_at_once(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner, developer = await sign_in(), await sign_in()
    project = await create_project(client, owner.headers, "shop")
    base = f"/api/v1/projects/{project['id']}"
    await add_member(db, project["id"], developer.user_id, BuiltinRole.DEVELOPER)
    before = await client.get(base, headers=developer.headers)
    version_before = (await cached_member(project["id"], developer.user_id))["ver"]

    removed = await client.delete(f"{base}/members/{developer.user_id}", headers=owner.headers)
    after = await client.get(base, headers=developer.headers)

    assert before.status_code == 200
    assert removed.status_code == 204
    cached = await cached_member(project["id"], developer.user_id)
    assert cached["deleted"] is True
    assert cached["ver"] > version_before
    assert after.status_code == 404


@pytest.mark.case(id="ACL-004")
async def test_new_role_applies_at_once(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner, admin = await sign_in(), await sign_in()
    project = await create_project(client, owner.headers, "shop")
    await add_member(db, project["id"], admin.user_id, BuiltinRole.ADMIN)
    environments = f"/api/v1/projects/{project['id']}/environments"
    created = await client.post(
        environments, json={"name": "Prod", "slug": "prod"}, headers=admin.headers
    )

    demoted = await client.patch(
        f"/api/v1/projects/{project['id']}/members/{admin.user_id}",
        json={"role": "viewer"},
        headers=owner.headers,
    )
    refused = await client.post(
        environments, json={"name": "Stage", "slug": "stage"}, headers=admin.headers
    )

    assert created.status_code == 201
    assert demoted.status_code == 200
    assert refused.status_code == 403
    assert (await cached_member(project["id"], admin.user_id))["role_key"] == "viewer"
