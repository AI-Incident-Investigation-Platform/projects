from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True)
class Dependency:
    from_service_id: UUID
    to_service_id: UUID
    kind: str


@dataclass(frozen=True)
class CatalogEntry:
    id: UUID
    external_names: tuple[str, ...]
    dependencies: tuple[Dependency, ...]


@dataclass(frozen=True)
class Catalog:
    project_id: UUID
    services: tuple[CatalogEntry, ...]
    generated_at: datetime
