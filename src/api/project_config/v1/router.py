from typing import Annotated
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Header, Query, Response

from src.api.project_config.service import ProjectConfigService
from src.api.project_config.snapshot_payload import AlertRule, AlertRuleWrite, Budgets
from src.api.project_config.v1.schemas import AlertRulePatch, ProjectConfigResponse
from src.core.security.dto import CurrentUser

router = APIRouter(prefix="/projects/{project_id}", tags=["projects"], route_class=DishkaRoute)
internal_router = APIRouter(tags=["internal"], route_class=DishkaRoute)


@router.get("/config")
async def get_config(
    project_id: UUID, user: FromDishka[CurrentUser], service: FromDishka[ProjectConfigService]
) -> ProjectConfigResponse:
    configuration = await service.get(user, project_id)
    return ProjectConfigResponse.model_validate(configuration, from_attributes=True)


@router.get("/alert-rules")
async def list_rules(
    project_id: UUID, user: FromDishka[CurrentUser], service: FromDishka[ProjectConfigService]
) -> list[AlertRule]:
    return (await service.get(user, project_id)).rules


@router.get("/alert-rules/{rule_id}")
async def get_rule(
    project_id: UUID,
    rule_id: UUID,
    user: FromDishka[CurrentUser],
    service: FromDishka[ProjectConfigService],
) -> AlertRule:
    return await service.get_rule(user, project_id, rule_id)


@router.post("/alert-rules", status_code=201)
async def create_rule(
    project_id: UUID,
    body: AlertRuleWrite,
    user: FromDishka[CurrentUser],
    service: FromDishka[ProjectConfigService],
) -> AlertRule:
    return await service.create_rule(user, project_id, body)


@router.patch("/alert-rules/{rule_id}")
async def update_rule(
    project_id: UUID,
    rule_id: UUID,
    body: AlertRulePatch,
    user: FromDishka[CurrentUser],
    service: FromDishka[ProjectConfigService],
) -> AlertRule:
    return await service.update_rule(user, project_id, rule_id, body.model_dump(exclude_unset=True))


@router.delete("/alert-rules/{rule_id}", status_code=204)
async def delete_rule(
    project_id: UUID,
    rule_id: UUID,
    user: FromDishka[CurrentUser],
    service: FromDishka[ProjectConfigService],
) -> None:
    await service.delete_rule(user, project_id, rule_id)


@router.get("/budgets")
async def get_budgets(
    project_id: UUID, user: FromDishka[CurrentUser], service: FromDishka[ProjectConfigService]
) -> Budgets:
    return (await service.get(user, project_id)).budgets


@router.put("/budgets")
async def set_budgets(
    project_id: UUID,
    body: Budgets,
    user: FromDishka[CurrentUser],
    service: FromDishka[ProjectConfigService],
) -> Budgets:
    return await service.set_budgets(user, project_id, body)


@internal_router.get("/projects/{project_id}/config")
async def get_snapshot(
    project_id: UUID,
    version: Annotated[int, Query(ge=1)],
    response: Response,
    service: FromDishka[ProjectConfigService],
    authorization: Annotated[str | None, Header()] = None,
) -> ProjectConfigResponse:
    snapshot = await service.snapshot(authorization, project_id, version)
    response.headers["Cache-Control"] = "no-store"
    return ProjectConfigResponse.model_validate(snapshot, from_attributes=True)
