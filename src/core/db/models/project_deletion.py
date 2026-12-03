from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.core.db.models.base import Base


class ProjectDeletion(Base):
    __tablename__ = "project_tombstones"

    project_id: Mapped[UUID] = mapped_column(primary_key=True)
    lifecycle_version: Mapped[int]
    requester_digest: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime | None] = mapped_column(index=True)
    next_attempt_at: Mapped[datetime] = mapped_column(index=True)
    participants: Mapped[dict[str, dict[str, Any]]] = mapped_column(JSONB)
