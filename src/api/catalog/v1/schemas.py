from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class CatalogDependency(BaseModel):
    from_service_id: UUID
    to_service_id: UUID
    kind: str


class CatalogService(BaseModel):
    id: UUID
    external_names: list[str]
    dependencies: list[CatalogDependency]


class CatalogResponse(BaseModel):
    project_id: UUID
    services: list[CatalogService]
    generated_at: datetime
