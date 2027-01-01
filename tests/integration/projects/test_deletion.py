import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import aio_pika
import pytest
from aiip_kit.messaging.amqp import to_amqp
from aiip_kit.messaging.message import MessageV1
from httpx import AsyncClient
from sqlalchemy import event, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.access.service import ProjectAccess
from src.core.config import cfg
from src.core.db.db import engine, session_maker
from src.core.db.models import Environment, Invitation, Project, ProjectConfigSnapshot, outbox
from src.core.db.models.project_deletion import ProjectDeletion
from src.core.db.uow import UnitOfWork
from src.core.project_deletion import ProjectCleanup
from src.core.users.service import UsersService
from src.main import container
from src.worker.project_cleanup.consumer import ProjectCleanupConsumer
from tests.integration.conftest import SignIn, UsersDirectory
from tests.integration.projects.test_projects import create_project
from tests.integration.projects.test_services import create_environment
from tests.support.tokens import issue_service_token


@pytest.mark.case(id="PROJECTS-DELETION-003")
@pytest.mark.parametrize("operation", ["project", "invite", "environment", "budget"])
async def test_delayed_write_after_delete(
    client: AsyncClient,
    sign_in: SignIn,
    users: UsersDirectory,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    owner, guest = await sign_in(), await sign_in()
    users.add(owner.user_id, "owner")
    users.add(guest.user_id, "guest")
    project = await create_project(client, owner.headers, "shop")
    pid = UUID(project["id"])
    url = f"/api/v1/projects/{pid}"
    environments = select(Environment.id, Environment.slug).where(Environment.project_id == pid)
    budgets = select(ProjectConfigSnapshot.version, ProjectConfigSnapshot.payload["budgets"]).where(
        ProjectConfigSnapshot.project_id == pid
    )
    if operation == "environment":
        await create_environment(client, owner.headers, str(pid), "dev")
    if operation == "budget":
        initial = await client.put(
            f"{url}/budgets", headers=owner.headers, json={"max_investigations_per_day": 5}
        )
        assert initial.status_code == 200
    before_environments = set(await db.execute(environments))
    before_budgets = (await db.execute(budgets)).all()
    await db.commit()
    requests = {
        "project": ("PATCH", url, {"name": "New"}),
        "invite": (
            "POST",
            f"{url}/invitations",
            {"user_id": str(guest.user_id), "role": "developer"},
        ),
        "environment": ("POST", f"{url}/environments", {"name": "Prod", "slug": "prod"}),
        "budget": ("PUT", f"{url}/budgets", {"max_investigations_per_day": 3}),
    }
    method, path, body = requests[operation]
    ready, resume = asyncio.Event(), asyncio.Event()
    target = UsersService.get_profiles if operation == "invite" else ProjectAccess.require

    async def pause(*args, **kwargs):
        result = await target(*args, **kwargs)
        ready.set()
        await resume.wait()
        return result

    monkeypatch.setattr(
        UsersService if operation == "invite" else ProjectAccess, target.__name__, pause
    )
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        write = group.create_task(client.request(method, path, headers=owner.headers, json=body))
        await ready.wait()
        deletion = await client.request(
            "DELETE", url, headers=owner.headers, json={"confirm_slug": "shop"}
        )
        assert deletion.status_code == 202
        messages = set(await db.scalars(select(outbox.c.message_id)))
        resume.set()
    assert set(await db.execute(environments)) == before_environments
    assert (await db.execute(budgets)).all() == before_budgets
    assert await db.scalar(select(Project.name).where(Project.id == pid)) == project["name"]
    assert await db.scalar(select(Invitation.id).where(Invitation.project_id == pid)) is None
    assert set(await db.scalars(select(outbox.c.message_id))) == messages
    assert write.result().status_code == 404


@pytest.mark.case(id="PROJECTS-DELETION-004")
@pytest.mark.parametrize("operation", ["environment", "project"])
async def test_delete_waits_for_writer(
    client: AsyncClient,
    sign_in: SignIn,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    url = f"/api/v1/projects/{project['id']}"
    if operation == "environment":
        env = await create_environment(client, owner.headers, project["id"], "dev")
        path = f"/api/v1/environments/{env['id']}"
        name = select(Environment.name).where(Environment.id == UUID(env["id"]))
        mode = "FOR KEY SHARE"
    else:
        path = url
        name = select(Project.name).where(Project.id == UUID(project["id"]))
        mode = "FOR UPDATE"

    ready, submitted, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    commit = UnitOfWork.commit
    holders: list[int] = []
    writers: list[int] = []
    deleters: list[int] = []

    def observe(conn, cursor, statement, *args):
        if not ready.is_set():
            if "FROM projects" in statement and mode in statement:
                holders.append(conn.connection.driver_connection.get_server_pid())
            if statement.startswith(("UPDATE environments ", "UPDATE projects ")):
                writers.append(conn.connection.driver_connection.get_server_pid())
        elif "FROM projects" in statement and "FOR UPDATE" in statement:
            if not submitted.is_set():
                deleters.append(conn.connection.driver_connection.get_server_pid())
                submitted.set()

    async def pause(self: UnitOfWork) -> None:
        if not ready.is_set():
            await self.flush()
            assert len(writers) == 1
            ready.set()
            await release.wait()
        await commit(self)

    monkeypatch.setattr(UnitOfWork, "commit", pause)
    event.listen(engine.sync_engine, "before_cursor_execute", observe)
    try:
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            write = group.create_task(
                client.patch(path, headers=owner.headers, json={"name": "New"})
            )
            await ready.wait()
            deletion = group.create_task(
                client.request("DELETE", url, headers=owner.headers, json={"confirm_slug": "shop"})
            )
            await submitted.wait()
            writer, deleter = writers[0], deleters[0]
            observer = await db.scalar(text("SELECT pg_backend_pid()"))
            assert len({observer, writer, deleter}) == 3
            blocked = text("SELECT pg_blocking_pids(:pid)")
            while await db.scalar(blocked, {"pid": deleter}) != [writer]:
                assert not deletion.done()
            assert holders == [writer]
            release.set()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", observe)
    assert write.result().status_code == 200
    assert deletion.result().status_code == 202
    assert await db.scalar(name) == "New"


@pytest.mark.case(id="PROJECTS-DELETION-001")
async def test_project_stays_deleting_until_all_participants_acknowledge(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner, stranger = await sign_in(), await sign_in()
    project = await create_project(client, owner.headers, "shop")
    project_id = UUID(project["id"])
    url = f"/api/v1/projects/{project_id}"
    wrong_slug = await client.request(
        "DELETE", url, json={"confirm_slug": "elsewhere"}, headers=owner.headers
    )
    assert wrong_slug.status_code == 422
    accepted = await client.request(
        "DELETE", url, json={"confirm_slug": "shop"}, headers=owner.headers
    )
    assert accepted.status_code == 202, accepted.text
    result = accepted.json()
    assert result["status"] == "deleting"
    version = result["lifecycle_version"]
    participants = [item["service"] for item in result["participants"]]
    assert participants == ["content", "incidents", "integrations", "notifications"]
    assert (await client.get(url, headers=owner.headers)).status_code == 404
    assert (await client.get(f"{url}/deletion", headers=stranger.headers)).status_code == 404

    token = issue_service_token("incidents", "projects", ["projects.acl.read"])
    acl = await client.get(
        "/internal/v1/acl",
        params={"project_id": str(project_id), "user_id": str(owner.user_id)},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert acl.json()["project_state"] == "deleting"
    assert acl.json()["lifecycle_version"] == version
    listed = (await client.get("/api/v1/projects", headers=owner.headers)).json()
    assert listed["items"] == []
    assert listed["total"] == listed["pages"] == 0
    other = await create_project(client, owner.headers, "second")
    listed = (await client.get("/api/v1/projects?per_page=1", headers=owner.headers)).json()
    assert [item["id"] for item in listed["items"]] == [other["id"]]
    assert listed["total"] == listed["pages"] == 1

    await db.execute(
        update(ProjectDeletion)
        .where(ProjectDeletion.project_id == project_id)
        .values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()
    async with container() as scope:
        await (await scope.get(ProjectCleanup)).maintain()
    status_url = f"{url}/deletion"
    retried = (await client.get(status_url, headers=owner.headers)).json()
    assert all(item["attempts"] == 2 for item in retried["participants"])

    async with await aio_pika.connect(cfg.rabbitmq.url) as connection:
        channel = await connection.channel()
        await ProjectCleanupConsumer(container).start(channel)
        exchange = await channel.get_exchange("projects.commands")

        async def acknowledge(participant: str, lifecycle_version: int) -> None:
            message = MessageV1.command(
                "cleanup.completed",
                participant,
                {
                    "project_id": str(project_id),
                    "participant": participant,
                    "lifecycle_version": lifecycle_version,
                },
                project_id=project_id,
                lifecycle_version=lifecycle_version,
            )
            await exchange.publish(to_amqp(message), routing_key=message.type, mandatory=True)

        await acknowledge(participants[-1], version - 1)
        for participant in participants[:-1]:
            await acknowledge(participant, version)
        async with asyncio.timeout(5):
            while True:
                progress = (await client.get(status_url, headers=owner.headers)).json()
                if sum(item["status"] == "done" for item in progress["participants"]) == 3:
                    break
                await asyncio.sleep(0.02)
        assert progress["status"] == "deleting"

        await acknowledge(participants[-1], version)
        await acknowledge(participants[-1], version)
        async with asyncio.timeout(5):
            while True:
                progress = (await client.get(status_url, headers=owner.headers)).json()
                if progress["status"] == "deleted":
                    break
                await asyncio.sleep(0.02)
        assert all(item["status"] == "done" for item in progress["participants"])


@pytest.mark.case(id="PROJECTS-DELETION-005")
@pytest.mark.parametrize("first", ["maintain", "accept"])
@pytest.mark.parametrize("rollback", [False, True])
async def test_last_ack_races_maintenance(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, first: str, rollback: bool
) -> None:
    project_id = uuid7()
    project = Project(id=project_id, slug=str(project_id), name="Cleanup")
    db.add(project)
    await db.flush()
    deletion = await ProjectCleanup(UnitOfWork(db)).start(project, uuid7())
    version = deletion.lifecycle_version
    last = "notifications"
    deletion.participants = {
        name: state if name == last else {**state, "status": "done"}
        for name, state in deletion.participants.items()
    }
    deletion.next_attempt_at = datetime.now(UTC) - timedelta(minutes=1)
    await db.commit()
    initial = deletion.participants
    events = select(outbox.c.body).where(outbox.c.body["project_id"].astext == str(project_id))
    original = (await db.scalars(events)).all()
    assert sorted(body["type"] for body in original) == [
        "control.project.deleting",
        "project.deleting",
    ]

    ready, release = asyncio.Event(), asyncio.Event()
    pid = text("SELECT pg_backend_pid()")
    async with session_maker() as maintenance, session_maker() as acknowledgement:
        maintainer = await maintenance.scalar(pid)
        receiver = await acknowledgement.scalar(pid)
        observer = await db.scalar(pid)
        assert len({maintainer, receiver, observer}) == 3
        retry = ProjectCleanup(UnitOfWork(maintenance))
        ack = ProjectCleanup(UnitOfWork(acknowledgement))
        leader = retry if first == "maintain" else ack
        finish = leader.uow.rollback if rollback else leader.uow.commit

        async def pause() -> None:
            ready.set()
            await release.wait()
            await finish()

        monkeypatch.setattr(leader.uow, "commit", pause)
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            if first == "maintain":
                group.create_task(retry.maintain())
                await ready.wait()
                waiting = group.create_task(ack.accept(project_id, version, last))
                blocked = text("SELECT pg_blocking_pids(:pid)")
                while await db.scalar(blocked, {"pid": receiver}) != [maintainer]:
                    assert not waiting.done()
            else:
                group.create_task(ack.accept(project_id, version, last))
                await ready.wait()
                # SKIP LOCKED должен вернуть управление до снятия блокировки.
                assert await retry.maintain() == "busy"
                assert not maintenance.in_transaction()
            await db.refresh(deletion)
            assert deletion.finished_at is None and deletion.participants == initial
            assert len((await db.scalars(events)).all()) == 2
            release.set()

    retried = (first == "maintain" and not rollback) or (first == "accept" and rollback)
    if first == "accept" and rollback:
        async with session_maker() as recovery:
            cleanup = ProjectCleanup(UnitOfWork(recovery))
            assert await cleanup.maintain() == 0
            await cleanup.accept(project_id, version, last)

    await db.refresh(deletion)
    finished = deletion.finished_at
    assert finished is not None and deletion.lifecycle_version == version == 2
    assert await db.scalar(select(Project.id).where(Project.id == project_id)) is None
    expected = {
        name: {
            "status": "done",
            "attempts": 2 if name == last and retried else 1,
            "last_error": None,
        }
        for name in initial
    }
    assert deletion.participants == expected
    async with session_maker() as duplicate:
        cleanup = ProjectCleanup(UnitOfWork(duplicate))
        await cleanup.accept(project_id, version, last)
        await cleanup.maintain()
    await db.refresh(deletion)
    assert deletion.finished_at == finished and deletion.participants == expected
    bodies = (await db.scalars(events)).all()
    assert all(body in bodies for body in original)
    extra = [body for body in bodies if body not in original]
    assert len(extra) == int(retried)
    if extra:
        assert extra[0]["type"] == "project.deleting"
        assert extra[0]["lifecycle_version"] == extra[0]["aggregate_version"] == version
        assert extra[0]["data"]["participants"] == [last]


@pytest.mark.case(id="PROJECTS-DELETION-002")
async def test_finished_tombstone_is_forgotten_after_seven_days(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    project_id = UUID(project["id"])
    accepted = await client.request(
        "DELETE",
        f"/api/v1/projects/{project_id}",
        json={"confirm_slug": "shop"},
        headers=owner.headers,
    )
    assert accepted.status_code == 202, accepted.text
    deletion = ProjectDeletion(
        project_id=UUID(str(uuid7())),
        lifecycle_version=2,
        requester_digest=ProjectCleanup.requester_digest(UUID(str(uuid7())), owner.user_id),
        started_at=datetime.now(UTC),
        finished_at=datetime.now(UTC) - timedelta(days=8),
        next_attempt_at=datetime.now(UTC),
        participants={
            service: {"status": "done", "attempts": 1, "last_error": None}
            for service in ("content", "incidents", "integrations", "notifications")
        },
    )
    db.add(deletion)
    await db.commit()

    async with container() as scope:
        await (await scope.get(ProjectCleanup)).maintain()

    remaining = {
        row.project_id: row
        for row in await db.scalars(
            select(ProjectDeletion)
            .where(ProjectDeletion.project_id.in_([deletion.project_id, project_id]))
            .execution_options(populate_existing=True)
        )
    }
    # квитанция старше 7 дней после завершения забыта, текущее удаление — на месте
    assert deletion.project_id not in remaining
    assert project_id in remaining
