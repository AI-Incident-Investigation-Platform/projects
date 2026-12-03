from datetime import datetime
from uuid import UUID

import pytest
from aiip_kit.messaging.message import MessageV1
from aiip_kit.messaging.publisher import FakePublisher
from aiip_kit.outbox.relay import OutboxRelay, RelaySettings
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.db.db import session_maker
from src.core.db.enums import BuiltinRole, Permission
from src.core.db.models import Role, outbox
from tests.integration.conftest import Mailbox, SignIn
from tests.integration.projects.test_invitations import invite
from tests.integration.projects.test_projects import create_project
from tests.support.users import UsersDirectory


@pytest.mark.case(id="PROJECTS-EVENTS-001")
async def test_project_and_membership_changes_write_outbox(
    client: AsyncClient,
    sign_in: SignIn,
    db: AsyncSession,
    mailbox: Mailbox,
    users: UsersDirectory,
) -> None:
    owner, guest = await sign_in(), await sign_in()
    users.add(owner.user_id, "owner")
    users.add(guest.user_id, "guest")
    project = await create_project(client, owner.headers, "shop")
    project_id = UUID(project["id"])
    project_url = f"/api/v1/projects/{project_id}"
    member_url = f"{project_url}/members/{guest.user_id}"

    assert (await client.patch(project_url, json={"name": "New"}, headers=owner.headers)).is_success
    assert (await client.patch(project_url, json={"name": "New"}, headers=owner.headers)).is_success
    created = await invite(client, owner.headers, str(project_id), guest.user_id, "viewer")
    assert created.status_code == 201
    assert (await mailbox.next_letter())["template"] == "projects.invitation"
    duplicate = await invite(client, owner.headers, str(project_id), guest.user_id, "viewer")
    assert duplicate.status_code == 409

    invitation = created.json()
    accept_url = f"/api/v1/invitations/{invitation['id']}/accept"
    for _ in range(2):
        assert (await client.post(accept_url, headers=guest.headers)).status_code == 200
        changed = await client.patch(member_url, json={"role": "developer"}, headers=owner.headers)
        assert changed.status_code == 200
    assert (await client.delete(member_url, headers=guest.headers)).status_code == 204

    bodies = await db.scalars(select(outbox.c.body).order_by(outbox.c.message_id))
    events = [MessageV1.model_validate(body) for body in bodies]
    assert [event.type for event in events] == [
        "project.changed",
        "member.added",
        "project.changed",
        "invitation.created",
        "letter.send",
        "member.added",
        "member.role_changed",
        "member.removed",
    ]
    assert all(event.producer == "projects" for event in events)
    assert all(event.project_id == project_id and event.lifecycle_version == 1 for event in events)
    assert events[1].data["role_key"] == "owner"
    project_events = [event for event in events if event.type == "project.changed"]
    assert [(event.aggregate_version, event.data["name"]) for event in project_events] == [
        (1, "Shop"),
        (2, "New"),
    ]
    assert events[3].data == {
        "project_id": str(project_id),
        "invitation_id": invitation["id"],
        "user_id": str(guest.user_id),
        "invited_by": str(owner.user_id),
        "role_key": "viewer",
        "expires_at": datetime.fromisoformat(invitation["expires_at"]).isoformat(),
    }
    assert events[4].type == "letter.send"
    assert events[4].data["template"] == "projects.invitation"
    membership_events = events[5:]
    assert [event.aggregate_version for event in membership_events] == [2, 3, 4]
    assert len({event.aggregate_id for event in membership_events}) == 1
    assert membership_events[1].data["role_key"] == "developer"
    assert membership_events[2].data == {
        "project_id": str(project_id),
        "user_id": str(guest.user_id),
    }


@pytest.mark.case(id="PROJECTS-EVENTS-002")
async def test_relay_retries_the_same_message(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner = await sign_in()
    await create_project(client, owner.headers, "shop")
    publisher = FakePublisher()
    publisher.fail_next = 1
    relay = OutboxRelay(session_maker, outbox, publisher, RelaySettings(batch_size=1))

    assert await relay.run_once() == 1
    failed = (await db.execute(select(outbox).where(outbox.c.attempts == 1))).one()
    assert failed.delivered_at is None and failed.parked_at is None
    assert publisher.published == []

    await db.execute(
        update(outbox)
        .where(outbox.c.message_id == failed.message_id)
        .values(available_at=func.now())
    )
    await db.commit()

    assert await relay.run_once() == 1
    assert await relay.run_once() == 1
    assert await relay.run_once() == 0
    destination, message, _ = next(
        entry for entry in publisher.published if entry[1].message_id == failed.message_id
    )
    assert message.model_dump(mode="json") == failed.body
    assert destination.exchange == "projects.events"
    assert destination.routing_key == message.type
    assert destination.mandatory


@pytest.mark.case(id="PROJECTS-EVENTS-003")
async def test_document_write_is_granted_only_to_editing_roles(db: AsyncSession) -> None:
    roles = {role.key: role for role in await db.scalars(select(Role))}
    assert {
        key for key, role in roles.items() if Permission.DOCUMENT_WRITE in role.permissions
    } == {BuiltinRole.OWNER, BuiltinRole.ADMIN, BuiltinRole.DEVELOPER}
