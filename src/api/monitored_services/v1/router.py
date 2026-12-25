from typing import Annotated
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Response, status

from src.api.monitored_services.dto import ServiceChanges, ServiceInput
from src.api.monitored_services.service import MonitoredServiceService
from src.api.monitored_services.v1.schemas import (
    CatalogValidationRequest,
    DependenciesResponse,
    DependencyWriteRequest,
    HealthCountsResponse,
    ServiceHealthResponse,
    ServiceResponse,
    ServicesPageResponse,
    ServiceUpdateRequest,
    ServiceWriteRequest,
    TopologyResponse,
)
from src.core.config import cfg
from src.core.security.dto import CurrentUser

router = APIRouter(tags=["services"], route_class=DishkaRoute)
internal_router = APIRouter(tags=["internal"], route_class=DishkaRoute)


@internal_router.post("/projects/{project_id}/catalog/validate", status_code=204)
async def validate_catalog(
    project_id: UUID,
    body: CatalogValidationRequest,
    service: FromDishka[MonitoredServiceService],
    current_user: FromDishka[CurrentUser],
) -> None:
    await service.validate_catalog(current_user, project_id, body.kind, body.ids)


@internal_router.get("/projects/{project_id}/health-counts")
async def get_health_counts(
    project_id: UUID,
    response: Response,
    service: FromDishka[MonitoredServiceService],
    current_user: FromDishka[CurrentUser],
    environment_id: UUID | None = None,
) -> HealthCountsResponse:
    healthy, total = await service.health_counts(current_user, project_id, environment_id)
    response.headers["Cache-Control"] = "no-store"
    return HealthCountsResponse(healthy_services=healthy, total_services=total)


@router.get("/projects/{project_id}/services")
async def list_services(
    project_id: UUID,
    service: FromDishka[MonitoredServiceService],
    current_user: FromDishka[CurrentUser],
    environment_id: UUID | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    per_page: Annotated[int, Query(ge=1, le=cfg.pagination.max_limit)] = (
        cfg.pagination.default_limit
    ),
) -> ServicesPageResponse:
    result = await service.list_services(current_user, project_id, environment_id, page, per_page)
    return ServicesPageResponse(
        items=[ServiceResponse.model_validate(item, from_attributes=True) for item in result.items],
        page=result.page,
        per_page=result.per_page,
        total=result.total,
        pages=result.pages,
    )


@router.post("/projects/{project_id}/services", status_code=status.HTTP_201_CREATED)
async def create_service(
    project_id: UUID,
    body: ServiceWriteRequest,
    service: FromDishka[MonitoredServiceService],
    current_user: FromDishka[CurrentUser],
) -> ServiceResponse:
    created = await service.create_service(
        current_user,
        project_id,
        ServiceInput(
            environment_id=body.environment_id,
            name=body.name,
            external_names=tuple(body.external_names),
            description=body.description,
            repository_url=body.repository_url,
            health_url=body.health_url,
        ),
    )
    return ServiceResponse.model_validate(created, from_attributes=True)


@router.get("/services/{service_id}")
async def get_service(
    service_id: UUID,
    service: FromDishka[MonitoredServiceService],
    current_user: FromDishka[CurrentUser],
) -> ServiceResponse:
    found = await service.get_service(current_user, service_id)
    return ServiceResponse.model_validate(found, from_attributes=True)


@router.patch("/services/{service_id}")
async def update_service(
    service_id: UUID,
    body: ServiceUpdateRequest,
    service: FromDishka[MonitoredServiceService],
    current_user: FromDishka[CurrentUser],
) -> ServiceResponse:
    updated = await service.update_service(
        current_user,
        service_id,
        ServiceChanges(
            provided=frozenset(body.model_fields_set),
            environment_id=body.environment_id,
            name=body.name,
            external_names=tuple(body.external_names) if body.external_names is not None else None,
            description=body.description,
            repository_url=body.repository_url,
            health_url=body.health_url,
        ),
    )
    return ServiceResponse.model_validate(updated, from_attributes=True)


@router.delete("/services/{service_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_service(
    service_id: UUID,
    service: FromDishka[MonitoredServiceService],
    current_user: FromDishka[CurrentUser],
) -> None:
    await service.delete_service(current_user, service_id)


@router.get("/services/{service_id}/dependencies")
async def list_dependencies(
    service_id: UUID,
    service: FromDishka[MonitoredServiceService],
    current_user: FromDishka[CurrentUser],
) -> DependenciesResponse:
    items = await service.list_dependencies(current_user, service_id)
    return DependenciesResponse.model_validate({"items": items}, from_attributes=True)


@router.put("/services/{service_id}/dependencies/{to_service_id}", status_code=204)
async def set_dependency(
    service_id: UUID,
    to_service_id: UUID,
    body: DependencyWriteRequest,
    service: FromDishka[MonitoredServiceService],
    current_user: FromDishka[CurrentUser],
) -> None:
    await service.set_dependency(current_user, service_id, to_service_id, body.kind)


@router.delete("/services/{service_id}/dependencies/{to_service_id}", status_code=204)
async def delete_dependency(
    service_id: UUID,
    to_service_id: UUID,
    service: FromDishka[MonitoredServiceService],
    current_user: FromDishka[CurrentUser],
) -> None:
    await service.delete_dependency(current_user, service_id, to_service_id)


@router.get("/projects/{project_id}/topology")
async def get_topology(
    project_id: UUID,
    environment_id: UUID,
    service: FromDishka[MonitoredServiceService],
    current_user: FromDishka[CurrentUser],
) -> TopologyResponse:
    topology = await service.topology(current_user, project_id, environment_id)
    return TopologyResponse.model_validate(topology, from_attributes=True)


@router.get("/services/{service_id}/health")
async def get_service_health(
    service_id: UUID,
    service: FromDishka[MonitoredServiceService],
    current_user: FromDishka[CurrentUser],
) -> ServiceHealthResponse:
    health = await service.service_health(current_user, service_id)
    return ServiceHealthResponse.model_validate(health, from_attributes=True)
