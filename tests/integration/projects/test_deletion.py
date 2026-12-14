import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import aio_pika
import pytest
from aiip_kit.messaging.amqp import to_amqp
from aiip_kit.messaging.message import MessageV1
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import cfg
from src.core.db.models.project_deletion import ProjectDeletion
from src.core.project_deletion import ProjectCleanup
from src.main import container
from src.worker.project_cleanup.consumer import ProjectCleanupConsumer
from tests.integration.conftest import SignIn
from tests.integration.projects.test_projects import create_project
from tests.support.tokens import issue_service_token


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
