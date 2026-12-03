from typing import Annotated
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Header, Query, Response
from pydantic import AwareDatetime

from src.api.investigation_context.service import InvestigationContextService
from src.api.investigation_context.v1.schemas import (
    ContextDeploymentResponse,
    ContextServiceResponse,
    InvestigationContextResponse,
)

router = APIRouter(tags=["internal"], route_class=DishkaRoute)


@router.get("/projects/{project_id}/investigation-context")
async def get_investigation_context(
    project_id: UUID,
    environment_id: UUID,
    service_id: Annotated[tuple[UUID, ...], Query()],
    time_from: Annotated[AwareDatetime, Query(alias="from")],
    time_to: Annotated[AwareDatetime, Query(alias="to")],
    response: Response,
    service: FromDishka[InvestigationContextService],
    authorization: Annotated[str | None, Header()] = None,
) -> InvestigationContextResponse:
    services, deployments = await service.get(
        authorization, project_id, environment_id, service_id, time_from, time_to
    )
    response.headers["Cache-Control"] = "no-store"
    return InvestigationContextResponse(
        services=tuple(ContextServiceResponse.model_validate(item) for item in services),
        deployments=tuple(ContextDeploymentResponse.model_validate(item) for item in deployments),
    )
