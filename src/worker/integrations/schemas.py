from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, model_validator

HealthStatus = Literal["healthy", "degraded", "critical"]


class TopologyEdgeData(BaseModel):
    from_service_id: UUID
    to_service_id: UUID
    last_observed_at: datetime | None = None


class TopologyObservedData(BaseModel):
    edges: list[TopologyEdgeData] = Field(max_length=500)

    @model_validator(mode="after")
    def _edges_present(self) -> TopologyObservedData:
        return self


class ServiceHealthChangedData(BaseModel):
    service_id: UUID
    status: HealthStatus
    error_rate_pct: float | None = Field(default=None, ge=0)
    latency_p95_ms: float | None = Field(default=None, ge=0)
    observed_at: AwareDatetime
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def _expires_after_observed(self) -> ServiceHealthChangedData:
        if self.expires_at <= self.observed_at:
            raise ValueError("expires_at должен быть позже observed_at")
        return self
