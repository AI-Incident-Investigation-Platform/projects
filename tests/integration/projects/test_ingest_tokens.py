import asyncio
import hashlib
import json
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import aio_pika
import pytest
from aiip_kit.api_tokens.reader import ApiTokenInfo, DragonflyApiTokenReader
from aiip_kit.errors import DependencyUnavailableError
from aiip_kit.messaging.amqp import to_amqp
from aiip_kit.messaging.message import MessageV1
from httpx import AsyncClient, Response
from redis.asyncio import Redis
from redis.asyncio.connection import Connection
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import cfg
from src.core.db.db import engine
from src.core.db.models import ApiToken
from src.main import container
from src.worker.token_usage.consumer import TOKEN_USED, TokenUsageConsumer
from tests.integration.conftest import SignIn
from tests.integration.projects.test_projects import create_project
from tests.integration.projects.test_services import create_environment
from tests.support.tokens import issue_service_token


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


async def lookup(client: AsyncClient, token_hash: str, scopes: list[str] | None = None) -> Response:
    token = issue_service_token("ingest", "projects", scopes or ["projects.tokens.read"])
    return await client.get(
        f"/internal/v1/api-tokens/{token_hash}", headers={"Authorization": f"Bearer {token}"}
    )


async def cached(token_hash: str) -> dict:
    raw = await (await container.get(Redis)).get(f"projects:token:{token_hash}")
    assert raw is not None
    value: dict = json.loads(raw)
    return value


async def issue(client: AsyncClient, sign_in: SignIn) -> tuple[dict, dict, dict[str, str]]:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    environment = await create_environment(client, owner.headers, project["id"], "prod")
    issued = await client.post(
        f"/api/v1/projects/{project['id']}/api-tokens",
        json={"name": "Alertmanager", "environment_id": environment["id"]},
        headers=owner.headers,
    )
    assert issued.status_code == 201
    return project, issued.json(), owner.headers


@pytest.mark.case(id="INGEST-TOKEN-008")
async def test_usage_batches(client: AsyncClient, sign_in: SignIn, db: AsyncSession) -> None:
    _, body, _ = await issue(client, sign_in)
    uid = UUID(body["token"]["id"])
    now = datetime.now(UTC)
    consumer = TokenUsageConsumer(container)
    queries = 0

    def count(*args: object) -> None:
        nonlocal queries
        queries += 1

    costs = []
    for size in (0, 1, 25, 10_000):
        now += timedelta(minutes=1)
        items = [{"token_id": str(uuid7()), "last_used_at": now.isoformat()} for _ in range(size)]
        if size:
            items[0] = {"token_id": str(uid), "last_used_at": now.isoformat()}
        if size > 1:
            items[-1] = {
                "token_id": str(uid),
                "last_used_at": (now - timedelta(days=1)).isoformat(),
            }
        message = MessageV1(
            kind="command", type=TOKEN_USED, producer="ingest", data={"items": items}
        )
        queries = 0
        event.listen(engine.sync_engine, "before_cursor_execute", count)
        try:
            await consumer.handle(message, 1)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", count)
        costs.append(queries)
        stored = await db.scalar(select(ApiToken.last_used_at).where(ApiToken.id == uid))
        assert stored == (now if size else None)
    assert costs == [0, 1, 1, 1]


@pytest.mark.case(id="INGEST-TOKEN-006")
async def test_concurrent_revoke_writes_once(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    project, body, headers = await issue(client, sign_in)
    token_id = body["token"]["id"]
    url = f"/api/v1/projects/{project['id']}/api-tokens/{token_id}"
    await db.execute(select(ApiToken).where(ApiToken.id == token_id).with_for_update())
    waiting = asyncio.Event()
    reads = writes = 0

    def observe(_conn: object, _cursor: object, statement: str, *args: object) -> None:
        nonlocal reads, writes
        if "FROM api_tokens" in statement:
            reads += 1
            if reads == 2:
                waiting.set()
        if statement.startswith("UPDATE api_tokens"):
            writes += 1

    event.listen(engine.sync_engine, "before_cursor_execute", observe)
    try:
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            tasks = [group.create_task(client.delete(url, headers=headers)) for _ in range(2)]
            await waiting.wait()
            await db.commit()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", observe)
    assert [task.result().status_code for task in tasks] == [204, 204]
    assert writes == 1
    assert (await cached(digest(body["secret"])))["state"] == "revoked"


@pytest.mark.case(id="INGEST-TOKEN-007")
async def test_deleted_token_batches(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    send = Connection.send_packed_command
    calls = 0

    async def counted(
        self: Connection, command: bytes | str | Iterable[bytes], check_health: bool = True
    ) -> None:
        nonlocal calls
        calls += 1
        await send(self, command, check_health)

    monkeypatch.setattr(Connection, "send_packed_command", counted)
    costs = []
    for size in (1, 25, 101):
        env = await create_environment(client, owner.headers, project["id"], f"env-{size}")
        hashes = [digest(f"test-{size}-{i}") for i in range(size)]
        db.add_all(
            ApiToken(
                project_id=project["id"],
                environment_id=env["id"],
                created_by=owner.user_id,
                token_hash=key,
                name="test",
                prefix="test",
                scopes=["alert.ingest"],
            )
            for key in hashes
        )
        await db.commit()
        assert (await lookup(client, hashes[0])).status_code == 200
        calls = 0
        response = await client.delete(f"/api/v1/environments/{env['id']}", headers=owner.headers)
        assert response.status_code == 204
        costs.append(calls)
        for key in hashes:
            assert (await cached(key))["state"] == "unknown"
    assert 0 < costs[0] == costs[1] == costs[2] - 1, costs


@pytest.mark.case(id="INGEST-TOKEN-005")
async def test_delayed_response_after_revoke(client: AsyncClient, sign_in: SignIn) -> None:
    project, body, headers = await issue(client, sign_in)
    secret = body["secret"]
    redis = await container.get(Redis)
    now = (await cached(digest(secret)))["fresh_until_ms"] + 1
    ready, release = asyncio.Event(), asyncio.Event()

    async def service_token() -> str:
        return issue_service_token("ingest", "projects", ["projects.tokens.read"])

    async def delay(response: Response) -> None:
        nonlocal now
        if response.request.url.path.startswith("/internal/v1/api-tokens/"):
            await response.aread()
            ready.set()
            await release.wait()
            now = response.json()["fresh_until_ms"] + 1

    reader = DragonflyApiTokenReader(
        redis, client, "http://testserver", service_token, clock_ms=lambda: now
    )

    async def resolve() -> None:
        with pytest.raises(DependencyUnavailableError, match="projects"):
            await reader.resolve(secret)

    client.event_hooks["response"].append(delay)
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        pending = group.create_task(resolve())
        await ready.wait()
        revoked = await client.delete(
            f"/api/v1/projects/{project['id']}/api-tokens/{body['token']['id']}", headers=headers
        )
        assert revoked.status_code == 204
        release.set()
        await pending
    client.event_hooks["response"].remove(delay)
    fresh_reader = DragonflyApiTokenReader(redis, client, "http://testserver", service_token)
    info = await fresh_reader.resolve(secret)
    assert info is not None and info.state == "revoked"


@pytest.mark.case(id="INGEST-TOKEN-001")
async def test_lookup_requires_scope_and_caches_unknown_digest(client: AsyncClient) -> None:
    unknown = "0" * 64

    wrong_scope = await lookup(client, unknown, ["projects.acl.read"])
    anonymous = await client.get(f"/internal/v1/api-tokens/{unknown}")
    malformed = await lookup(client, "not-a-digest")
    missing = await lookup(client, unknown)

    assert wrong_scope.status_code == 403
    assert anonymous.status_code == 401
    assert malformed.status_code == 422
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "api_token.unknown"
    negative = await cached(unknown)
    assert negative["state"] == "unknown"
    assert negative["fresh_until_ms"] - negative["observed_at_ms"] == 1000


@pytest.mark.case(id="INGEST-TOKEN-002")
async def test_issue_and_revoke_rewrite_cache_at_once(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    project, body, headers = await issue(client, sign_in)
    token_hash = digest(body["secret"])
    after_issue = await cached(token_hash)

    found = await lookup(client, token_hash)
    revoked = await client.delete(
        f"/api/v1/projects/{project['id']}/api-tokens/{body['token']['id']}", headers=headers
    )
    after_revoke = await cached(token_hash)
    await db.execute(
        update(ApiToken)
        .where(ApiToken.id == UUID(body["token"]["id"]))
        .values(revoked_at=None, expires_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    await db.commit()
    expired = await lookup(client, token_hash)

    assert after_issue["state"] == "active"
    assert after_issue["ver"] == 1
    assert found.status_code == 200
    assert found.headers["cache-control"] == "no-store"
    info = ApiTokenInfo.from_json(found.json())
    assert info.project_id == UUID(project["id"])
    assert info.allows("alert.ingest", datetime.now(UTC))
    assert revoked.status_code == 204
    assert after_revoke["state"] == "revoked"
    assert after_revoke["ver"] == 2
    assert expired.json()["state"] == "expired"
    # в кэше остаётся отзыв: версия 2 старше снимка истёкшего токена
    assert (await cached(token_hash))["state"] == "revoked"


@pytest.mark.case(id="INGEST-TOKEN-003")
async def test_token_used_moves_last_used_at_forward_only(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    _, body, _ = await issue(client, sign_in)
    token_id = body["token"]["id"]
    connection = await aio_pika.connect(cfg.rabbitmq.url)
    channel = await connection.channel(publisher_confirms=True)
    await TokenUsageConsumer(container).start(channel)
    exchange = await channel.get_exchange(f"{cfg.service.name}.commands")
    later = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
    earlier = later - timedelta(hours=1)

    async def send(used_at: datetime) -> None:
        message = MessageV1(
            kind="command",
            type=TOKEN_USED,
            producer="ingest",
            data={"items": [{"token_id": token_id, "last_used_at": used_at.isoformat()}]},
        )
        await exchange.publish(to_amqp(message), routing_key=TOKEN_USED)

    async def last_used() -> datetime | None:
        db.expire_all()
        return await db.scalar(select(ApiToken.last_used_at).where(ApiToken.id == UUID(token_id)))

    async def wait_for(expected: datetime) -> None:
        for _ in range(100):
            if await last_used() == expected:
                return
            await asyncio.sleep(0.05)
        raise AssertionError(f"last_used_at != {expected}: {await last_used()}")

    try:
        await send(later)
        await wait_for(later)
        await send(earlier)
        await send(later)
        await asyncio.sleep(0.3)
        assert await last_used() == later
    finally:
        await connection.close()


@pytest.mark.case(id="INGEST-TOKEN-004")
async def test_environment_delete_invalidates_cached_key(
    client: AsyncClient, sign_in: SignIn
) -> None:
    project, body, headers = await issue(client, sign_in)
    token_hash = digest(body["secret"])
    active = await cached(token_hash)
    assert active["state"] == "active"
    url = f"/api/v1/environments/{active['environment_id']}"
    assert (await client.delete(url, headers=headers)).status_code == 204
    invalidated = await cached(token_hash)
    assert invalidated["state"] == "unknown"
    assert invalidated["ver"] > active["ver"]
    assert (await lookup(client, token_hash)).status_code == 404
    tokens = await client.get(f"/api/v1/projects/{project['id']}/api-tokens", headers=headers)
    assert tokens.json()["items"] == []
