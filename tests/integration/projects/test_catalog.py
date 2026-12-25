from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import pytest
from aiip_kit.messaging.message import MessageV1
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.db.db import engine
from src.core.db.models import MonitoredService, ObservedEdge, ServiceHealth, outbox
from src.main import container
from src.worker.integrations.consumer import IntegrationsConsumer
from tests.integration.conftest import SignIn
from tests.integration.projects.test_projects import create_project
from tests.integration.projects.test_services import create_environment, create_service
from tests.support.tokens import issue_access_token, issue_service_token


@pytest.mark.case(id="CATALOG-001")
async def test_dependencies_are_saved_without_catalog_events(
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
    assert catalog_events.all() == []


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


@pytest.mark.case(id="CATALOG-006")
async def test_health_counts_include_services_beyond_topology_limit(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner, stranger = await sign_in(), await sign_in()
    project = await create_project(client, owner.headers, "shop")
    prod = await create_environment(client, owner.headers, project["id"], "prod")
    stage = await create_environment(client, owner.headers, project["id"], "stage")
    url = f"/internal/v1/projects/{project['id']}/health-counts"
    token = issue_access_token(owner.user_id, owner.session_id)
    headers = {"Authorization": f"Bearer {token}"}
    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers=stranger.headers)).status_code == 404
    assert (await client.get(url, headers=headers)).json() == {
        "healthy_services": 0,
        "total_services": 0,
    }

    ids = [uuid7() for _ in range(1002)]
    db.add_all(
        MonitoredService(
            id=service_id,
            project_id=project["id"],
            environment_id=prod["id"] if index < 1001 else stage["id"],
            name=f"api-{index}",
        )
        for index, service_id in enumerate(ids)
    )
    await db.flush()
    now = datetime.now(UTC)
    for index, status, minutes in [
        (0, "healthy", 5),
        (1, "healthy", -1),
        (2, "degraded", 5),
        (1000, "healthy", 5),
        (1001, "healthy", 5),
    ]:
        db.add(
            ServiceHealth(
                service_id=ids[index], status=status, expires_at=now + timedelta(minutes=minutes)
            )
        )
    await db.commit()
    counts = await client.get(url, headers=headers)
    assert counts.headers["cache-control"] == "no-store"
    assert counts.json() == {"healthy_services": 3, "total_services": 1002}
    params = {"environment_id": prod["id"]}
    filtered = await client.get(url, headers=headers, params=params)
    assert filtered.json() == {"healthy_services": 2, "total_services": 1001}

    health_queries = 0

    def count_health_queries(_conn: object, _cursor: object, statement: str, *args: object) -> None:
        nonlocal health_queries
        if "service_health" in statement:
            health_queries += 1

    event.listen(engine.sync_engine, "before_cursor_execute", count_health_queries)
    try:
        topology = await client.get(
            f"/api/v1/projects/{project['id']}/topology", headers=headers, params=params
        )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count_health_queries)
    assert health_queries == 1
    services = topology.json()["services"]
    assert [item["service_id"] for item in services] == [str(uid) for uid in ids[:1000]]
    assert [item["status"] for item in services[:4]] == [
        "healthy",
        "unknown",
        "degraded",
        "unknown",
    ]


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
