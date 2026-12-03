from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import pytest
from aiip_kit.messaging.message import MessageV1
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.db.models import ObservedEdge, outbox
from src.main import container
from src.worker.integrations.consumer import IntegrationsConsumer
from tests.integration.conftest import SignIn
from tests.integration.projects.test_projects import create_project
from tests.integration.projects.test_services import create_environment, create_service
from tests.support.tokens import issue_service_token


@pytest.mark.case(id="CATALOG-001")
async def test_dependencies_are_configured_and_published(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    prod = await create_environment(client, owner.headers, project["id"], "prod")
    first = await create_service(client, owner.headers, project["id"], prod["id"], "checkout")
    second = await create_service(client, owner.headers, project["id"], prod["id"], "payments")
    url = f"/api/v1/services/{first['id']}/dependencies/{second['id']}"

    saved = await client.put(url, json={"kind": "calls"}, headers=owner.headers)
    listed = await client.get(f"/api/v1/services/{first['id']}/dependencies", headers=owner.headers)
    self_link = await client.put(
        f"/api/v1/services/{first['id']}/dependencies/{first['id']}",
        json={"kind": "calls"},
        headers=owner.headers,
    )
    deleted = await client.delete(url, headers=owner.headers)
    empty = await client.get(f"/api/v1/services/{first['id']}/dependencies", headers=owner.headers)
    catalog_events = await db.scalars(
        select(outbox.c.body).where(outbox.c.body["type"].astext == "catalog.changed")
    )

    assert saved.status_code == 204
    assert listed.json()["items"] == [
        {
            "from_service_id": first["id"],
            "to_service_id": second["id"],
            "kind": "calls",
        }
    ]
    assert self_link.status_code == 422
    assert self_link.json()["error"]["code"] == "service.dependency_invalid"
    assert deleted.status_code == 204
    assert empty.json()["items"] == []
    assert {event["data"]["project_id"] for event in catalog_events} == {project["id"]}


@pytest.mark.case(id="CATALOG-002")
async def test_internal_catalog_lists_services_and_dependencies(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    prod = await create_environment(client, owner.headers, project["id"], "prod")
    first = await create_service(client, owner.headers, project["id"], prod["id"], "checkout")
    second = await create_service(client, owner.headers, project["id"], prod["id"], "payments")
    await client.put(
        f"/api/v1/services/{first['id']}/dependencies/{second['id']}",
        json={"kind": "calls"},
        headers=owner.headers,
    )
    url = f"/internal/v1/projects/{project['id']}/catalog"
    denied = await client.get(url, headers=owner.headers)
    token = issue_service_token("integrations", "projects", ["projects.catalog.read"])
    allowed = await client.get(url, headers={"Authorization": f"Bearer {token}"})

    assert denied.status_code == 401
    assert allowed.status_code == 200
    body = allowed.json()
    assert {item["id"]: item["external_names"] for item in body["services"]} == {
        first["id"]: ["checkout"],
        second["id"]: ["payments"],
    }
    checkout = next(item for item in body["services"] if item["id"] == first["id"])
    assert checkout["dependencies"] == [
        {"from_service_id": first["id"], "to_service_id": second["id"], "kind": "calls"}
    ]


@pytest.mark.case(id="CATALOG-003")
async def test_topology_uses_observed_edges_and_reports_unknown_health(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    prod = await create_environment(client, owner.headers, project["id"], "prod")
    first = await create_service(client, owner.headers, project["id"], prod["id"], "checkout")
    second = await create_service(client, owner.headers, project["id"], prod["id"], "payments")
    db.add(
        ObservedEdge(
            project_id=project["id"],
            from_service_id=first["id"],
            to_service_id=second["id"],
            evidence_source="traces",
        )
    )
    await db.commit()

    topology = await client.get(
        f"/api/v1/projects/{project['id']}/topology",
        params={"environment_id": prod["id"]},
        headers=owner.headers,
    )
    health = await client.get(f"/api/v1/services/{first['id']}/health", headers=owner.headers)

    assert topology.status_code == 200
    assert [item["service_id"] for item in topology.json()["services"]] == [
        first["id"],
        second["id"],
    ]
    assert [item["status"] for item in topology.json()["services"]] == ["unknown", "unknown"]
    assert topology.json()["edges"] == [
        {
            "from_service_id": first["id"],
            "to_service_id": second["id"],
            "evidence_source": "traces",
            "last_observed_at": None,
        }
    ]
    assert health.status_code == 200
    assert health.json()["status"] == "unknown"


@pytest.mark.case(id="CATALOG-004")
async def test_service_health_changed_updates_only_its_service(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    prod = await create_environment(client, owner.headers, project["id"], "prod")
    first = await create_service(client, owner.headers, project["id"], prod["id"], "checkout")
    second = await create_service(client, owner.headers, project["id"], prod["id"], "payments")
    observed = datetime.now(UTC)

    def event(service_id: str, status: str, at: datetime, project_id: UUID) -> MessageV1:
        return MessageV1.event(
            "service.health_changed",
            "integrations",
            {
                "service_id": service_id,
                "status": status,
                "error_rate_pct": 4.5,
                "latency_p95_ms": 320.0,
                "observed_at": at.isoformat(),
                "expires_at": (at + timedelta(minutes=5)).isoformat(),
            },
            project_id=project_id,
            lifecycle_version=1,
        )

    consumer = IntegrationsConsumer(container)
    await consumer.handle(event(first["id"], "degraded", observed, UUID(project["id"])), 1)
    # чужой проект — наблюдение не применяется
    await consumer.handle(event(second["id"], "critical", observed, uuid7()), 1)
    # опоздавшее наблюдение не перетирает свежее
    await consumer.handle(
        event(first["id"], "healthy", observed - timedelta(minutes=10), UUID(project["id"])), 1
    )

    updated = await client.get(f"/api/v1/services/{first['id']}/health", headers=owner.headers)
    untouched = await client.get(f"/api/v1/services/{second['id']}/health", headers=owner.headers)

    assert updated.status_code == 200
    assert updated.json()["status"] == "degraded"
    assert updated.json()["error_rate_pct"] == 4.5
    assert updated.json()["latency_p95_ms"] == 320.0
    assert datetime.fromisoformat(updated.json()["updated_at"]) == observed
    assert untouched.json()["status"] == "unknown"


@pytest.mark.case(id="CATALOG-005")
async def test_expired_service_health_is_reported_as_unknown(
    client: AsyncClient, sign_in: SignIn
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    prod = await create_environment(client, owner.headers, project["id"], "prod")
    service = await create_service(client, owner.headers, project["id"], prod["id"], "checkout")
    observed = datetime.now(UTC) - timedelta(minutes=10)
    message = MessageV1.event(
        "service.health_changed",
        "integrations",
        {
            "service_id": service["id"],
            "status": "healthy",
            "error_rate_pct": 0.1,
            "latency_p95_ms": 40.0,
            "observed_at": observed.isoformat(),
            "expires_at": (observed + timedelta(minutes=5)).isoformat(),
        },
        project_id=UUID(project["id"]),
        lifecycle_version=1,
    )

    await IntegrationsConsumer(container).handle(message, 1)

    response = await client.get(f"/api/v1/services/{service['id']}/health", headers=owner.headers)
    assert response.status_code == 200
    assert response.json()["status"] == "unknown"
    assert response.json()["error_rate_pct"] is None
