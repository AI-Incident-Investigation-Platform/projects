from datetime import datetime
from uuid import UUID, uuid7

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.core.db.enums import DeploymentStatus
from src.core.db.models.base import Base


class Deployment(Base):
    __table_args__ = (
        ForeignKeyConstraint(
            ["service_id", "environment_id", "project_id"],
            [
                "monitored_services.id",
                "monitored_services.environment_id",
                "monitored_services.project_id",
            ],
        ),
        UniqueConstraint("project_id", "source_key"),
        Index(
            "ix_deployments_investigation_context",
            "project_id",
            "environment_id",
            "service_id",
            "deployed_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    environment_id: Mapped[UUID]
    service_id: Mapped[UUID]
    source: Mapped[str]
    source_event_id: Mapped[str]
    # Ingest не ограничивает длину source и source_event_id; ключ B-tree должен быть коротким.
    source_key: Mapped[str] = mapped_column(String(64))
    version: Mapped[str]
    commit_sha: Mapped[str | None]
    deployed_at: Mapped[datetime]
    status: Mapped[DeploymentStatus]
    source_url: Mapped[str | None]
