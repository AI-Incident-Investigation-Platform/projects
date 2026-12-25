import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import aio_pika
import pytest
from aiip_kit.messaging.amqp import to_amqp
from aiip_kit.messaging.message import MessageV1
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import cfg
from src.core.db.models.deployment_receipt import DeploymentReceipt
from src.main import container
from src.worker.deployments.consumer import DeploymentConsumer
from tests.integration.conftest import SignIn
from tests.integration.projects.test_projects import create_project
from tests.integration.projects.test_services import create_environment, create_service
from tests.support.tokens import issue_service_token

DEPLOYMENTS = "/api/v1/deployments"


async def publish_deployment(
    exchange: aio_pika.abc.AbstractExchange,
    command: MessageV1,
) -> None:
    await exchange.publish(to_amqp(command), routing_key=command.type, mandatory=True)


@pytest.mark.case(id="PROJECTS-DEPLOYMENTS-001")
async def test_ingested_deployment_is_deduplicated_and_available_in_ai_context(
    client: AsyncClient, sign_in: SignIn
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    project_id = UUID(project["id"])
    environment = await client.post(
        f"/api/v1/projects/{project_id}/environments",
        json={"name": "Production", "slug": "prod"},
        headers=owner.headers,
    )
    assert environment.status_code == 201, environment.text
    environment_id = environment.json()["id"]
    registered = await client.post(
        f"/api/v1/projects/{project_id}/services",
        json={"name": "checkout", "environment_id": environment_id, "external_names": ["shop"]},
        headers=owner.headers,
    )
    assert registered.status_code == 201, registered.text
    service_id = registered.json()["id"]
    deployed_at = datetime.now(UTC)
    payload = {
        "project_id": str(project_id),
        "environment_id": environment_id,
        "service_id": service_id,
        "source": "ci",
        "source_event_id": str(uuid7()),
        "status": "succeeded",
        "version": "v1.2.3",
        "commit_sha": "9f2c1ab",
        "deployed_at": deployed_at.isoformat(),
        "source_url": "https://example.test/private-deployment",
    }
    data = {"receipt_id": str(uuid7()), "token_id": str(uuid7()), "environment_id": environment_id}
    command = MessageV1.command(
        "deployment.received",
        "ingest",
        {**data, "payload": payload},
        project_id=project_id,
        lifecycle_version=1,
    )
    path = f"/internal/v1/projects/{project_id}/investigation-context"
    params = {
        "environment_id": environment_id,
        "service_id": service_id,
        "from": deployed_at.isoformat(),
        "to": deployed_at.isoformat(),
    }
    assert (await client.get(path, params=params)).status_code == 401
    wrong_scope = issue_service_token("incidents", "projects", ["projects.acl.read"])
    denied = await client.get(
        path, params=params, headers={"Authorization": f"Bearer {wrong_scope}"}
    )
    assert denied.status_code == 403
    token = issue_service_token("incidents", "projects", ["projects.config.read"])
    headers = {"Authorization": f"Bearer {token}"}
    lookup = f"/internal/v1/projects/{project_id}/alert-services"
    query = {"environment_id": environment_id, "service_ids": [], "external_name": "shop"}
    assert (await client.post(lookup, json=query)).status_code == 401
    result = await client.post(lookup, json=query, headers=headers)
    assert [row["id"] for row in result.json()] == [service_id]
    query["external_name"] = "missing"
    assert (await client.post(lookup, json=query, headers=headers)).json() == []
    query["environment_id"] = str(uuid7())
    assert (await client.post(lookup, json=query, headers=headers)).json() is None

    connection = await aio_pika.connect(cfg.rabbitmq.url)
    async with connection:
        channel = await connection.channel()
        await DeploymentConsumer(container).start(channel)
        exchange = await channel.get_exchange("projects.commands")
        await exchange.publish(to_amqp(command), routing_key=command.type, mandatory=True)
        await exchange.publish(to_amqp(command), routing_key=command.type, mandatory=True)

        async with asyncio.timeout(5):
            while True:
                response = await client.get(path, params=params, headers=headers)
                assert response.status_code == 200, response.text
                result = response.json()
                if result["deployments"]:
                    break
                await asyncio.sleep(0.02)

        assert [item["id"] for item in result["services"]] == [service_id]
        assert [item["version"] for item in result["deployments"]] == ["v1.2.3"]
        assert result["deployments"][0]["commit_sha"] == "9f2c1ab"
        assert "source_url" not in result["deployments"][0]
        stage = await create_environment(client, owner.headers, str(project_id), "stage")
        url = f"/api/v1/services/{service_id}"
        moved = await client.patch(url, headers=owner.headers, json={"environment_id": stage["id"]})
        deleted = await client.delete(url, headers=owner.headers)
        for conflict in (moved, deleted):
            assert conflict.status_code == 409
            assert conflict.json()["error"]["code"] == "service.has_deployments"
        preserved = await client.get(path, params=params, headers=headers)
        assert preserved.json()["deployments"] == result["deployments"]
        later = {
            **params,
            "from": (deployed_at + timedelta(seconds=1)).isoformat(),
            "to": (deployed_at + timedelta(minutes=1)).isoformat(),
        }
        assert (await client.get(path, params=later, headers=headers)).json()["deployments"] == []
        wrong_env = {**params, "environment_id": str(uuid7())}
        assert (await client.get(path, params=wrong_env, headers=headers)).json() == {
            "services": [],
            "deployments": [],
        }


@pytest.mark.case(id="PROJECTS-DEPLOYMENTS-002")
async def test_deployments_are_read_through_project_scoped_api(
    client: AsyncClient, sign_in: SignIn
) -> None:
    owner, stranger = await sign_in(), await sign_in()
    project = await create_project(client, owner.headers, "shop")
    prod = await create_environment(client, owner.headers, project["id"], "prod")
    checkout = await create_service(client, owner.headers, project["id"], prod["id"], "checkout")
    payments = await create_service(client, owner.headers, project["id"], prod["id"], "payments")
    project_id = UUID(project["id"])
    deployed_at = datetime.now(UTC)

    def command(
        service: dict, version: str, source: str, deploy_status: str, hours_ago: int = 0
    ) -> MessageV1:
        payload = {
            "project_id": project["id"],
            "environment_id": prod["id"],
            "service_id": service["id"],
            "source": source,
            "source_event_id": str(uuid7()),
            "status": deploy_status,
            "version": version,
            "commit_sha": "9f2c1ab",
            "deployed_at": (deployed_at - timedelta(hours=hours_ago)).isoformat(),
            "source_url": "https://example.test/runs/1",
        }
        data = {
            "receipt_id": str(uuid7()),
            "token_id": str(uuid7()),
            "environment_id": prod["id"],
        }
        return MessageV1.command(
            "deployment.received",
            "ingest",
            {**data, "payload": payload},
            project_id=project_id,
            lifecycle_version=1,
        )

    listed = f"/api/v1/projects/{project_id}/deployments"
    connection = await aio_pika.connect(cfg.rabbitmq.url)
    async with connection:
        channel = await connection.channel()
        await DeploymentConsumer(container).start(channel)
        exchange = await channel.get_exchange("projects.commands")
        await publish_deployment(exchange, command(checkout, "v1.2.3", "ci", "succeeded"))
        await publish_deployment(exchange, command(payments, "v2.0.0", "cd", "failed"))
        await publish_deployment(
            exchange, command(checkout, "v0.9.0", "ci", "rolled_back", hours_ago=1)
        )
        async with asyncio.timeout(5):
            while True:
                page = await client.get(listed, headers=owner.headers)
                assert page.status_code == 200, page.text
                if len(page.json()["items"]) == 3:
                    break
                await asyncio.sleep(0.02)

    items = page.json()["items"]
    # порядок — по времени выкатки, не по моменту приёма
    assert [item["version"] for item in items] == ["v2.0.0", "v1.2.3", "v0.9.0"]
    assert {item["service_id"] for item in items} == {checkout["id"], payments["id"]}
    assert items[0]["status"] == "failed"
    assert items[0]["commit_sha"] == "9f2c1ab"
    assert items[0]["source_url"] == "https://example.test/runs/1"

    only_checkout = await client.get(
        listed, params={"service_id": checkout["id"]}, headers=owner.headers
    )
    assert [item["version"] for item in only_checkout.json()["items"]] == ["v1.2.3", "v0.9.0"]
    assert only_checkout.json()["total"] == 2
    assert only_checkout.json()["pages"] == 1

    other_environment = await client.get(
        listed, params={"environment_id": str(uuid7())}, headers=owner.headers
    )
    assert other_environment.json()["items"] == []
    assert other_environment.json()["total"] == 0

    first_page = await client.get(listed, params={"per_page": 2}, headers=owner.headers)
    assert [item["version"] for item in first_page.json()["items"]] == ["v2.0.0", "v1.2.3"]
    assert [first_page.json()[key] for key in ("page", "per_page", "total", "pages")] == [
        1,
        2,
        3,
        2,
    ]
    second_page = await client.get(listed, params={"per_page": 2, "page": 2}, headers=owner.headers)
    assert [item["version"] for item in second_page.json()["items"]] == ["v0.9.0"]
    assert second_page.json()["page"] == 2

    beyond = await client.get(listed, params={"page": 5}, headers=owner.headers)
    assert beyond.json()["items"] == []

    by_service = await client.get(
        f"/api/v1/services/{checkout['id']}/deployments", headers=owner.headers
    )
    assert [item["version"] for item in by_service.json()["items"]] == ["v1.2.3", "v0.9.0"]

    detail = await client.get(f"{DEPLOYMENTS}/{items[2]['id']}", headers=owner.headers)
    assert detail.status_code == 200
    assert detail.json()["version"] == "v0.9.0"
    assert detail.json()["status"] == "rolled_back"

    assert (await client.get(f"{DEPLOYMENTS}/{uuid7()}", headers=owner.headers)).status_code == 404
    assert (await client.get(listed, headers=stranger.headers)).status_code == 404
    assert (
        await client.get(f"{DEPLOYMENTS}/{items[2]['id']}", headers=stranger.headers)
    ).status_code == 404


@pytest.mark.case(id="PROJECTS-DEPLOYMENTS-003")
async def test_receipt_reports_the_outcome_of_processing(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    prod = await create_environment(client, owner.headers, project["id"], "prod")
    service = await create_service(client, owner.headers, project["id"], prod["id"], "checkout")
    project_id = UUID(project["id"])
    deployed_at = datetime.now(UTC)

    def command(source_event_id: str) -> MessageV1:
        payload = {
            "project_id": project["id"],
            "environment_id": prod["id"],
            "service_id": service["id"],
            "source": "ci",
            "source_event_id": source_event_id,
            "status": "succeeded",
            "version": "v1.2.3",
            "deployed_at": deployed_at.isoformat(),
        }
        data = {
            "receipt_id": str(uuid7()),
            "token_id": str(uuid7()),
            "environment_id": prod["id"],
        }
        return MessageV1.command(
            "deployment.received",
            "ingest",
            {**data, "payload": payload},
            project_id=project_id,
            lifecycle_version=1,
        )

    connection = await aio_pika.connect(cfg.rabbitmq.url)
    async with connection:
        channel = await connection.channel()
        await DeploymentConsumer(container).start(channel)
        exchange = await channel.get_exchange("projects.commands")
        # факт, его точный повтор (тот же message_id — снимается inbox),
        # повтор источника с той же парой ключей факта (данные те же)
        # и несовместимый дубль: тот же ключ, другие данные
        fact = command("run-1")
        await exchange.publish(to_amqp(fact), routing_key=fact.type, mandatory=True)
        await exchange.publish(to_amqp(fact), routing_key=fact.type, mandatory=True)
        replay = command("run-1")
        await exchange.publish(to_amqp(replay), routing_key=replay.type, mandatory=True)
        clashing = command("run-1")
        clashing.data["payload"]["version"] = "v9.9.9"
        await exchange.publish(to_amqp(clashing), routing_key=clashing.type, mandatory=True)
        await asyncio.sleep(2)

    receipts = list(
        await db.scalars(
            select(DeploymentReceipt).order_by(
                DeploymentReceipt.created_at, DeploymentReceipt.receipt_id
            )
        )
    )
    assert [receipt.status.value for receipt in receipts] == ["stored", "duplicate", "rejected"]

    internal = "/internal/v1/ingest/receipts"
    assert (await client.get(f"{internal}/{uuid7()}")).status_code == 401
    wrong_scope = issue_service_token("ingest", "projects", ["projects.tokens.read"])
    denied = await client.get(
        f"{internal}/{uuid7()}", headers={"Authorization": f"Bearer {wrong_scope}"}
    )
    assert denied.status_code == 403
    token = issue_service_token("ingest", "projects", ["projects.receipts.read"])
    headers = {"Authorization": f"Bearer {token}"}

    stored_receipt, duplicate_receipt, _rejected = receipts
    known = await client.get(f"{internal}/{stored_receipt.receipt_id}", headers=headers)
    assert known.status_code == 200
    assert known.json()["project_id"] == str(project_id)
    assert known.json()["status"] == "stored"
    replayed = await client.get(f"{internal}/{duplicate_receipt.receipt_id}", headers=headers)
    assert replayed.json()["status"] == "duplicate"
    rejected_read = await client.get(f"{internal}/{receipts[2].receipt_id}", headers=headers)
    assert rejected_read.json()["status"] == "rejected"
    unknown = await client.get(f"{internal}/{uuid7()}", headers=headers)
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "receipt.not_found"
