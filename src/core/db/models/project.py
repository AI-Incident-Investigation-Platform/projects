from datetime import datetime
from uuid import UUID, uuid7

from sqlalchemy import BigInteger, String, func
from sqlalchemy.orm import Mapped, mapped_column

from src.core.db.models.base import Base


class Project(Base):
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(server_default="")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    # растёт при любом изменении доступа: по ней Dragonfly отбрасывает запись прав из старого чтения
    acl_version: Mapped[int] = mapped_column(BigInteger, server_default="1")
    avatar_id: Mapped[UUID | None] = mapped_column(default=None)
    avatar_content_type: Mapped[str | None] = mapped_column(String(64), default=None)
    event_version: Mapped[int] = mapped_column(BigInteger, server_default="1")
