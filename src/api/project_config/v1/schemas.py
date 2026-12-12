from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.api.project_config.snapshot_payload import (
    AlertAutostart,
    AlertCorrelation,
    AlertMatch,
    AlertRule,
    Budgets,
)


class AlertRulePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment_id: UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=160)
    match: AlertMatch | None = None
    correlation: AlertCorrelation | None = None
    autostart: AlertAutostart | None = None
    priority: int | None = None

    @model_validator(mode="after")
    def reject_null_fields(self) -> Self:
        if any(
            getattr(self, field) is None for field in self.model_fields_set - {"environment_id"}
        ):
            raise ValueError("Только environment_id можно очистить")
        return self


class CatalogService(BaseModel):
    id: UUID
    external_names: list[str]


class ProjectConfigResponse(BaseModel):
    project_id: UUID
    version: int
    applied_version: int | None = None
    rules: list[AlertRule] = Field(default_factory=list)
    budgets: Budgets = Field(default_factory=Budgets)
    services: list[CatalogService] = Field(default_factory=list)
