from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True)
class ServiceInput:
    environment_id: UUID
    name: str
    external_names: tuple[str, ...]
    description: str | None
    repository_url: str | None
    health_url: str | None


@dataclass(frozen=True)
class ServiceChanges:
    """Частичное изменение сервиса: None — поле не меняется.

    URL можно очистить: присланные поля перечислены в `provided`, и присланный None стирает URL.
    """

    provided: frozenset[str]
    environment_id: UUID | None = None
    name: str | None = None
    external_names: tuple[str, ...] | None = None
    description: str | None = None
    repository_url: str | None = None
    health_url: str | None = None


@dataclass(frozen=True)
class Dependency:
    from_service_id: UUID
    to_service_id: UUID
    kind: str


@dataclass(frozen=True)
class ServiceHealth:
    service_id: UUID
    status: str
    error_rate_pct: float | None
    latency_p95_ms: float | None
    updated_at: datetime


@dataclass(frozen=True)
class TopologyEdge:
    from_service_id: UUID
    to_service_id: UUID
    evidence_source: str
    last_observed_at: datetime | None


@dataclass(frozen=True)
class Topology:
    services: tuple[ServiceHealth, ...]
    edges: tuple[TopologyEdge, ...]
    generated_at: datetime
