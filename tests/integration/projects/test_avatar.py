import asyncio
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.pool import AsyncAdaptedQueuePool
from starlette.types import Receive, Scope, Send

from src.core.access.service import ProjectAccess
from src.core.config import cfg
from src.core.db.db import engine, session_maker
from src.core.db.enums import BuiltinRole, Permission
from src.core.db.exc import DatabaseUnavailableError
from src.core.db.models import Project
from src.core.db.models.avatar import Avatar
from src.core.db.uow import UnitOfWork
from src.core.project_deletion import ProjectCleanup
from src.core.s3.dto import StoredObject
from src.core.s3.exc import S3TimeoutError
from src.core.s3.service import S3Service
from src.core.security.dto import CurrentUser
from src.main import app, container
from src.worker.avatars import AvatarCleanup
from tests.integration.conftest import SignIn
from tests.integration.projects.test_projects import create_project
from tests.support.members import add_member


async def version(pid: UUID) -> UUID | None:
    async with session_maker() as observer:
        return await observer.scalar(select(Project.avatar_id).where(Project.id == pid))


@pytest.mark.case(id="PROJ-AVATAR-007")
@pytest.mark.parametrize("change", ["role", "delete", "replace"])
async def test_avatar_first(
    client: AsyncClient,
    sign_in: SignIn,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    owner, admin = await sign_in(), await sign_in()
    pid = UUID((await create_project(client, owner.headers, "shop"))["id"])
    await add_member(db, str(pid), admin.user_id, BuiltinRole.ADMIN)
    base = f"/api/v1/projects/{pid}"
    path = base + "/avatar"
    ready, submitted = asyncio.Event(), asyncio.Event()
    backends: list[int] = []
    commit = UnitOfWork.commit
    written: list[UUID | None] = []

    async def pause(self: UnitOfWork) -> None:
        if backends and not ready.is_set():
            project = await self.projects.get_by_id(pid)
            assert project is not None
            written.append(project.avatar_id)
            ready.set()
            await submitted.wait()
            holder, contender = backends
            blocked = text("SELECT :holder = ANY(pg_blocking_pids(:contender))")
            async with session_maker() as observer:
                while not await observer.scalar(
                    blocked, {"holder": holder, "contender": contender}
                ):
                    pass
        await commit(self)

    def observe(conn, cursor, statement, *args):
        if "FROM projects" in statement and "FOR UPDATE" in statement:
            backends.append(conn.connection.driver_connection.get_server_pid())
            if ready.is_set():
                submitted.set()

    monkeypatch.setattr(UnitOfWork, "commit", pause)
    event.listen(engine.sync_engine, "before_cursor_execute", observe)
    try:
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            first = group.create_task(client.put(path + "?body=a", headers=admin.headers))
            await ready.wait()
            assert await version(pid) is None
            if change == "role":
                second = await client.patch(
                    f"{base}/members/{admin.user_id}",
                    json={"role": "viewer"},
                    headers=owner.headers,
                )
            elif change == "delete":
                second = await client.request(
                    "DELETE", base, json={"confirm_slug": "shop"}, headers=owner.headers
                )
            else:
                second = await client.put(path + "?body=b", headers=owner.headers)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", observe)
    assert first.result().status_code == 204
    assert second.status_code == {"role": 200, "delete": 202, "replace": 204}[change]
    assert written[0] is not None
    assert (await version(pid) == written[0]) == (change != "replace")
    s3 = await container.get(S3Service)
    assert (await s3.get(f"projects/{pid}/{written[0]}") is None) == (change == "replace")
    visible = await client.get(path, headers=owner.headers)
    if change == "delete":
        assert visible.status_code == 404
    else:
        assert visible.content == (b"b" if change == "replace" else b"a")


@pytest.mark.case(id="PROJ-AVATAR-001")
async def test_avatar_contract(client: AsyncClient, sign_in: SignIn, db: AsyncSession) -> None:
    owner, viewer, outsider = await sign_in(), await sign_in(), await sign_in()
    pid = (await create_project(client, owner.headers, "shop"))["id"]
    await add_member(db, pid, viewer.user_id, BuiltinRole.VIEWER)
    path = f"/api/v1/projects/{pid}/avatar"
    missing = await client.put(path, content=b"ignored", headers=owner.headers)
    assert missing.status_code == 422
    assert missing.json()["error"]["details"]["errors"][0]["field"] == "query.body"
    for method in ("PUT", "DELETE"):
        for headers, status in (({}, 401), (viewer.headers, 403), (outsider.headers, 404)):
            reply = await client.request(method, path + "?body=a", headers=headers)
            assert reply.status_code == status
    assert await version(UUID(pid)) is None
    for value in ("a", "b"):
        reply = await client.put(path + "?body=" + value, content=b"ignored", headers=owner.headers)
        assert reply.status_code == 204
        if value == "a":
            first = await version(UUID(pid))
    assert (await client.get(path)).status_code == 401
    assert (await client.get(path, headers=outsider.headers)).status_code == 404
    assert (await client.get(f"{path}?v={first}", headers=viewer.headers)).status_code == 404
    assert (await client.get(path, headers=viewer.headers)).content == b"b"
    project = await client.get(f"/api/v1/projects/{pid}", headers=viewer.headers)
    assert f"/projects/{pid}/{await version(UUID(pid))}?" in project.json()["avatar_url"]
    assert await version(UUID(pid)) != first
    for _ in range(2):
        assert (await client.delete(path, headers=owner.headers)).status_code == 204
    assert (await client.get(path, headers=owner.headers)).status_code == 404


async def upload(path: str, headers: dict[str, str], size: int) -> int:
    # httpx ограничивает длину URL ещё до вызова ASGI.
    async def with_query(scope: Scope, receive: Receive, send: Send) -> None:
        await app({**scope, "query_string": b"body=" + b"x" * size}, receive, send)

    transport = ASGITransport(app=with_query, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        reply = await client.put(path, headers={**headers, "Origin": "http://testserver"})
        return reply.status_code


@pytest.mark.case(id="PROJ-AVATAR-002")
async def test_avatar_limit(client: AsyncClient, sign_in: SignIn) -> None:
    owner = await sign_in()
    pid = UUID((await create_project(client, owner.headers, "shop"))["id"])
    path = f"/api/v1/projects/{pid}/avatar"
    status = await upload(path, owner.headers, cfg.avatars.max_bytes + 1)
    assert (status, await version(pid)) == (422, None)


@pytest.mark.case(id="PROJ-AVATAR-003")
@pytest.mark.parametrize("method", ["PUT", "DELETE"])
@pytest.mark.parametrize("change", ["role", "remove", "delete", "cascade"])
async def test_avatar_access(
    client: AsyncClient,
    sign_in: SignIn,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    change: str,
) -> None:
    owner, admin = await sign_in(), await sign_in()
    pid = UUID((await create_project(client, owner.headers, "shop"))["id"])
    await add_member(db, str(pid), admin.user_id, BuiltinRole.ADMIN)
    base = f"/api/v1/projects/{pid}"
    path = base + "/avatar"
    assert (await client.put(path + "?body=a", headers=owner.headers)).status_code == 204
    old = await version(pid)
    s3 = await container.get(S3Service)
    put = s3.put
    uploaded: list[str] = []

    async def record(key: str, data: bytes, content_type: str) -> None:
        await put(key, data, content_type)
        uploaded.append(key)

    monkeypatch.setattr(s3, "put", record)
    checked, resume = asyncio.Event(), asyncio.Event()
    require = ProjectAccess.require

    async def pause(
        self: ProjectAccess, project_id: UUID, current_user: CurrentUser, permission: Permission
    ) -> frozenset[str]:
        result = await require(self, project_id, current_user, permission)
        if current_user.user_id == admin.user_id:
            checked.set()
            await resume.wait()
        return result

    monkeypatch.setattr(ProjectAccess, "require", pause)
    member = f"{base}/members/{admin.user_id}"
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        pending = group.create_task(client.request(method, path + "?body=b", headers=admin.headers))
        await checked.wait()
        if change == "role":
            reply = await client.patch(member, json={"role": "viewer"}, headers=owner.headers)
            assert reply.status_code == 200
        elif change == "remove":
            assert (await client.delete(member, headers=owner.headers)).status_code == 204
        else:
            reply = await client.request(
                "DELETE", base, json={"confirm_slug": "shop"}, headers=owner.headers
            )
            assert reply.status_code == 202
            if change == "cascade":
                state = reply.json()
                for item in state["participants"]:
                    async with container() as scope:
                        cleanup = await scope.get(ProjectCleanup)
                        await cleanup.accept(pid, state["lifecycle_version"], item["service"])
                assert await db.scalar(select(Project.id).where(Project.id == pid)) is None
        resume.set()
    assert pending.result().status_code == (403 if change == "role" else 404)
    assert len(uploaded) == (1 if method == "PUT" else 0)
    for key in uploaded:
        assert key != f"projects/{pid}/{old}"
        assert await s3.get(key) is None
    if change == "cascade":
        assert await db.scalar(select(Project.id).where(Project.id == pid)) is None
        assert (await client.get(path, headers=owner.headers)).status_code == 404
    else:
        assert await version(pid) == old
        assert await s3.get(f"projects/{pid}/{old}") is not None


@pytest.mark.case(id="PROJ-AVATAR-004")
@pytest.mark.parametrize("size", [72, 65536, 1048576])
async def test_avatar_cost(
    client: AsyncClient, sign_in: SignIn, monkeypatch: pytest.MonkeyPatch, size: int
) -> None:
    owner = await sign_in()
    pid = UUID((await create_project(client, owner.headers, "shop"))["id"])
    path = f"/api/v1/projects/{pid}/avatar"
    s3 = await container.get(S3Service)
    calls = []
    sql = []

    def count(conn, cursor, statement, *args):
        sql.append(statement)

    for method in ("put", "get", "delete"):
        operation = getattr(s3, method)

        async def measured(*args, original=operation, name=method, **kwargs):
            assert isinstance(engine.pool, AsyncAdaptedQueuePool)
            busy = engine.pool.checkedout()
            async with session_maker() as observer:
                free = await observer.scalar(
                    select(Project.id).where(Project.id == pid).with_for_update(skip_locked=True)
                )
            calls.append((name, busy, free == pid))
            return await original(*args, **kwargs)

        monkeypatch.setattr(s3, method, measured)
    event.listen(engine.sync_engine, "before_cursor_execute", count)
    try:
        for _ in range(2):
            assert await upload(path, owner.headers, size) == 204
        assert len((await client.get(path, headers=owner.headers)).content) == size
        for _ in range(2):
            assert (await client.delete(path, headers=owner.headers)).status_code == 204
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count)
    assert calls == [(name, 0, True) for name in ("put", "put", "delete", "get", "delete")]
    assert len(sql) <= 29  # регистрация, публикация, снятие и подтверждение удаления


@pytest.mark.case(id="PROJ-AVATAR-005")
@pytest.mark.parametrize("failure", ["lock", "put", "before", "after", "cleanup", "read"])
async def test_avatar_failure(
    client: AsyncClient,
    sign_in: SignIn,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    owner = await sign_in()
    pid = UUID((await create_project(client, owner.headers, "shop"))["id"])
    path = f"/api/v1/projects/{pid}/avatar"
    assert (await client.put(path + "?body=a", headers=owner.headers)).status_code == 204
    old = await version(pid)
    s3 = await container.get(S3Service)
    put, commit = s3.put, UnitOfWork.commit
    keys: list[str] = []

    async def write(key: str, data: bytes, content_type: str) -> None:
        keys.append(key)
        await put(key, data, content_type)
        if failure == "put":
            raise S3TimeoutError()

    async def uncertain(self: UnitOfWork) -> None:
        if not keys:
            return await commit(self)
        if failure == "after":
            await commit(self)
        raise DatabaseUnavailableError()

    async def timeout(key: str) -> None:
        raise S3TimeoutError()

    with monkeypatch.context() as patch:
        patch.setattr(s3, "put", write)
        if failure == "lock":
            await db.get(Project, pid, with_for_update=True)
        elif failure in ("before", "after"):
            patch.setattr(UnitOfWork, "commit", uncertain)
        elif failure in ("cleanup", "read"):
            patch.setattr(s3, "get" if failure == "read" else "delete", timeout)
        reply = (
            await client.get(path, headers=owner.headers)
            if failure == "read"
            else await client.put(path + "?body=b", headers=owner.headers)
        )
        await db.rollback()
    assert reply.status_code == {"cleanup": 204, "put": 504, "read": 504}.get(failure, 503)
    changed = failure in ("cleanup", "after")
    assert (await version(pid) != old) == changed
    assert (await client.get(path, headers=owner.headers)).content == (b"b" if changed else b"a")
    assert (await client.put(path + "?body=c", headers=owner.headers)).status_code == 204
    assert (await client.get(path, headers=owner.headers)).content == b"c"
    assert (await s3.get(f"projects/{pid}/{old}") is not None) == changed
    if keys:
        assert (await s3.get(keys[0]) is not None) == (failure in ("put", "before"))
    async with session_maker() as session:
        await session.execute(
            update(Avatar)
            .where(Avatar.owner_id == pid, Avatar.due.is_not(None))
            .values(due=func.now())
        )
        await AvatarCleanup(UnitOfWork(session), s3).maintain()
    assert await s3.get(f"projects/{pid}/{old}") is None
    if keys:
        assert await s3.get(keys[0]) is None
    assert (await client.get(path, headers=owner.headers)).content == b"c"


@pytest.mark.case(id="PROJ-AVATAR-006")
async def test_avatar_replace(
    client: AsyncClient, sign_in: SignIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await sign_in()
    pid = UUID((await create_project(client, owner.headers, "shop"))["id"])
    path = f"/api/v1/projects/{pid}/avatar"
    assert (await client.put(path + "?body=a", headers=owner.headers)).status_code == 204
    s3 = await container.get(S3Service)
    get = s3.get
    entered, resume = asyncio.Event(), asyncio.Event()

    async def pause(key: str) -> StoredObject | None:
        entered.set()
        await resume.wait()
        return await get(key)

    monkeypatch.setattr(s3, "get", pause)
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        pending = group.create_task(client.get(path, headers=owner.headers))
        await entered.wait()
        replacement = await client.put(path + "?body=b", headers=owner.headers)
        resume.set()
    assert (
        replacement.status_code,
        pending.result().status_code,
        pending.result().content == b"b",
    ) == (204, 200, True)
