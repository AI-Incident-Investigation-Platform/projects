from typing import Annotated
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query

from src.api.deployments.service import DeploymentReadService
from src.api.deployments.v1.schemas import DeploymentResponse, DeploymentsPageResponse
from src.core.config import cfg
from src.core.security.dto import CurrentUser

router = APIRouter(tags=["deployments"], route_class=DishkaRoute)


@router.get("/projects/{project_id}/deployments")
async def list_project_deployments(
    project_id: UUID,
    service: FromDishka[DeploymentReadService],
    current_user: FromDishka[CurrentUser],
    environment_id: UUID | None = None,
    service_id: UUID | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    per_page: Annotated[int, Query(ge=1, le=cfg.pagination.max_limit)] = (
        cfg.pagination.default_limit
    ),
) -> DeploymentsPageResponse:
    result = await service.list_for_project(
        current_user, project_id, environment_id, service_id, page, per_page
    )
    return DeploymentsPageResponse(
        items=[
            DeploymentResponse.model_validate(item, from_attributes=True) for item in result.items
        ],
        page=result.page,
        per_page=result.per_page,
        total=result.total,
        pages=result.pages,
    )


@router.get("/services/{service_id}/deployments")
async def list_service_deployments(
    service_id: UUID,
    service: FromDishka[DeploymentReadService],
    current_user: FromDishka[CurrentUser],
    page: Annotated[int, Query(ge=1)] = 1,
    per_page: Annotated[int, Query(ge=1, le=cfg.pagination.max_limit)] = (
        cfg.pagination.default_limit
    ),
) -> DeploymentsPageResponse:
    result = await service.list_for_service(current_user, service_id, page, per_page)
    return DeploymentsPageResponse(
        items=[
            DeploymentResponse.model_validate(item, from_attributes=True) for item in result.items
        ],
        page=result.page,
        per_page=result.per_page,
        total=result.total,
        pages=result.pages,
    )


@router.get("/deployments/{deployment_id}")
async def get_deployment(
    deployment_id: UUID,
    service: FromDishka[DeploymentReadService],
    current_user: FromDishka[CurrentUser],
) -> DeploymentResponse:
    return DeploymentResponse.model_validate(
        await service.get(current_user, deployment_id), from_attributes=True
    )
