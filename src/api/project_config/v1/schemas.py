from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

type Severity = Literal["critical", "high", "medium", "low"]


class AlertMatch(BaseModel):
    labels: dict[str, str] = Field(default_factory=dict)
    severity_at_least: Severity | None = None


class AlertCorrelation(BaseModel):
    keys: list[str]
    window_seconds: int = Field(ge=60, le=86400)


class AlertAutostart(BaseModel):
    enabled: bool
    cooldown_seconds: int = Field(ge=0)
    min_severity: Severity


class AlertRuleWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment_id: UUID | None = None
    name: str = Field(min_length=1, max_length=160)
    match: AlertMatch
    correlation: AlertCorrelation
    autostart: AlertAutostart
    priority: int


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


class AlertRule(AlertRuleWrite):
    id: UUID
    project_id: UUID
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ExecutionBudget(BaseModel):
    max_steps: int = Field(default=20, ge=1, le=20)
    max_tool_calls: int = Field(default=40, ge=1, le=40)
    timeout_seconds: int = Field(default=1200, ge=1, le=1200)


class Budgets(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_investigations_per_day: int = Field(default=100, ge=0)
    agent_budget: ExecutionBudget = Field(default_factory=ExecutionBudget)
    max_incidents_per_hour: int = Field(default=10000, ge=0)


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
