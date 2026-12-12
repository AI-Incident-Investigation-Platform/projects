from typing import Annotated
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Header, Response

from src.api.catalog.service import ProjectCatalogService
from src.api.catalog.v1.schemas import CatalogResponse

router = APIRouter(tags=["internal"], route_class=DishkaRoute)


@router.get("/projects/{project_id}/catalog")
async def get_catalog(
    project_id: UUID,
    response: Response,
    service: FromDishka[ProjectCatalogService],
    authorization: Annotated[str | None, Header()] = None,
) -> CatalogResponse:
    catalog = await service.get(authorization, project_id)
    response.headers["Cache-Control"] = "no-store"
    return CatalogResponse.model_validate(catalog, from_attributes=True)
