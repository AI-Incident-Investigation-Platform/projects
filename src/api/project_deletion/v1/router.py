from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter

from src.api.project_deletion.service import ProjectDeletionService
from src.api.project_deletion.v1.schemas import ProjectDeleteRequest, ProjectDeletionResponse
from src.core.security.dto import CurrentUser

router = APIRouter(prefix="/projects/{project_id}", tags=["projects"], route_class=DishkaRoute)


@router.delete("", status_code=202)
async def delete_project(
    project_id: UUID,
    body: ProjectDeleteRequest,
    user: FromDishka[CurrentUser],
    service: FromDishka[ProjectDeletionService],
) -> ProjectDeletionResponse:
    return ProjectDeletionResponse.from_record(
        await service.request(project_id, user, body.confirm_slug)
    )


@router.get("/deletion")
async def get_project_deletion(
    project_id: UUID, user: FromDishka[CurrentUser], service: FromDishka[ProjectDeletionService]
) -> ProjectDeletionResponse:
    return ProjectDeletionResponse.from_record(await service.get(project_id, user))
