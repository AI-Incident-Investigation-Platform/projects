from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid7

import pytest

from src.api.invitations.v1.schemas import InvitationResponse
from src.api.projects.v1.schemas import ProjectResponse
from src.core.config import cfg
from src.core.db.dto.invitation import InvitationDTO
from src.core.db.dto.project import ProjectDTO
from src.core.db.dto.role import RoleDTO
from src.core.db.enums import InvitationStatus


@pytest.mark.case(id="API-AVATAR-001")
def test_avatar_url() -> None:
    owner, version = uuid7(), uuid7()
    response = ProjectResponse(
        id=owner,
        avatar_id=version,
        created_at=datetime.now(UTC),
        name="Shop",
        slug="shop",
        description="",
    )
    url = urlsplit(response.model_dump()["avatar_url"])
    assert url.netloc == "s3.localhost"
    assert url.path == f"/{cfg.s3.bucket}/projects/{owner}/{version}"
    query = parse_qs(url.query)
    assert "v" not in query
    assert query["X-Amz-Expires"] == ["300"]
    assert query["X-Amz-SignedHeaders"] == ["host"]
    assert "X-Amz-Signature" in query
    response.avatar_id = None
    assert response.model_dump()["avatar_url"] is None


@pytest.mark.case(id="API-AVATAR-002")
def test_only_active_inbox_item_includes_avatar() -> None:
    now = datetime.now(UTC)
    guest = uuid7()
    invitation = InvitationDTO(
        id=uuid7(),
        project=ProjectDTO(uuid7(), "shop", "Shop", "", now, uuid7()),
        user_id=guest,
        role=RoleDTO(uuid7(), "viewer", "Viewer", ()),
        invited_by=uuid7(),
        status=InvitationStatus.PENDING,
        created_at=now,
        expires_at=now + timedelta(days=1),
        responded_at=None,
    )
    inbox = InvitationResponse.for_recipient
    assert inbox(invitation, guest).project.avatar_url
    assert inbox(invitation, uuid7()).project.avatar_url is None
    assert inbox(replace(invitation, expires_at=now), guest).project.avatar_url is None
    for status in InvitationStatus:
        if status != InvitationStatus.PENDING:
            assert inbox(replace(invitation, status=status), guest).project.avatar_url is None
    response = InvitationResponse.model_validate(invitation, from_attributes=True)
    assert response.project.avatar_url is None
