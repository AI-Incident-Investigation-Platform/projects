from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

type HttpUrlString = Annotated[str, Field(max_length=2048, pattern=r"^https?://\S+$")]
type ExternalName = Annotated[str, Field(min_length=1, max_length=160)]


class CatalogValidationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["service", "environment"]
    ids: list[UUID] = Field(min_length=1, max_length=100)


class ServiceWriteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment_id: UUID
    name: str = Field(min_length=1, max_length=160)
    external_names: list[ExternalName] = Field(default_factory=list, max_length=50)
    description: str | None = Field(default=None, max_length=2000)
    repository_url: HttpUrlString | None = None
    health_url: HttpUrlString | None = None


class ServiceUpdateRequest(BaseModel):
    """Частичное изменение: не переданное поле не меняется; null очищает только URL."""

    model_config = ConfigDict(extra="forbid")

    environment_id: UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=160)
    external_names: list[ExternalName] | None = Field(default=None, max_length=50)
    description: str | None = Field(default=None, max_length=2000)
    repository_url: HttpUrlString | None = None
    health_url: HttpUrlString | None = None

    @model_validator(mode="after")
    def _forbid_null(self) -> Self:
        nullable = {"repository_url", "health_url"}
        nulls = [f for f in self.model_fields_set - nullable if getattr(self, f) is None]
        if nulls:
            raise ValueError(f"поля не могут быть null: {', '.join(sorted(nulls))}")
        return self


class ServiceResponse(BaseModel):
    id: UUID
    project_id: UUID
    environment_id: UUID
    name: str
    external_names: list[str]
    description: str
    repository_url: str | None
    health_url: str | None
    created_at: datetime


class ServicesPageResponse(BaseModel):
    items: list[ServiceResponse]
    page: int
    per_page: int
    total: int
    pages: int


class DependencyWriteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(default="calls", min_length=1, max_length=32)


class DependencyResponse(BaseModel):
    from_service_id: UUID
    to_service_id: UUID
    kind: str


class DependenciesResponse(BaseModel):
    items: list[DependencyResponse]


class HealthCountsResponse(BaseModel):
    healthy_services: int
    total_services: int


class ServiceHealthResponse(BaseModel):
    service_id: UUID
    status: str
    error_rate_pct: float | None
    latency_p95_ms: float | None
    updated_at: datetime


class TopologyEdgeResponse(BaseModel):
    from_service_id: UUID
    to_service_id: UUID
    evidence_source: str
    last_observed_at: datetime | None


class TopologyResponse(BaseModel):
    services: list[ServiceHealthResponse]
    edges: list[TopologyEdgeResponse]
    generated_at: datetime
