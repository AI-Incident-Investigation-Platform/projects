import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import UUID, uuid7

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import event, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.db.db import engine
from src.core.db.enums import BuiltinRole, InvitationStatus
from src.core.db.models import Invitation, Membership, Project, outbox
from src.core.db.repositories.invitation import InvitationRepository
from src.core.db.uow import UnitOfWork
from src.core.users.service import UsersService
from tests.integration.conftest import Mailbox, SignIn
from tests.integration.projects.test_projects import create_project
from tests.support.members import add_member
from tests.support.users import UsersDirectory


async def invite(
    client: AsyncClient, headers: dict[str, str], project_id: str, user_id: UUID, role: str
) -> Response:
    return await client.post(
        f"/api/v1/projects/{project_id}/invitations",
        json={"user_id": str(user_id), "role": role},
        headers=headers,
    )


@pytest.mark.case(id="INVITE-006")
@pytest.mark.parametrize("expires", [False, True])
async def test_accept_waits_for_deletion_before_locking_invitation(
    client: AsyncClient,
    sign_in: SignIn,
    users: UsersDirectory,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    expires: bool,
) -> None:
    owner, guest = await sign_in(), await sign_in()
    users.add(owner.user_id, "owner")
    users.add(guest.user_id, "guest")
    pid = (await create_project(client, owner.headers, "shop"))["id"]
    created = await invite(client, owner.headers, pid, guest.user_id, "developer")
    iid = UUID(created.json()["id"])
    url = f"/api/v1/invitations/{iid}/accept"
    version = select(Project.acl_version).where(Project.id == UUID(pid))
    before = await db.scalar(version)
    assert before is not None
    deadline = await db.scalar(select(Invitation.expires_at).where(Invitation.id == iid))
    assert deadline is not None
    clock = Mock()
    clock.now.return_value = deadline - timedelta(microseconds=1)
    monkeypatch.setattr("src.api.invitations.service.datetime", clock)
    ready, submitted, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    accepted = asyncio.Event()
    commit = UnitOfWork.commit
    lock = InvitationRepository.lock_project_for_accept
    backends: list[int] = []
    writes: list[str] = []

    def observe(conn, cursor, statement, *args):
        if ready.is_set() and statement.startswith(("INSERT ", "UPDATE ", "DELETE ")):
            writes.append(statement.split()[0])
        if ("FROM projects" in statement and "FOR " in statement) or statement.startswith(
            "UPDATE projects "
        ):
            if not ready.is_set() and backends:
                return
            backends.append(conn.connection.driver_connection.get_server_pid())
            if ready.is_set():
                submitted.set()

    async def pause(self: UnitOfWork) -> None:
        if not ready.is_set():
            await self.flush()
            ready.set()
            await release.wait()
        await commit(self)

    async def wait_for_202(self: InvitationRepository, invitation_id: UUID, user_id: UUID) -> bool:
        locked = await lock(self, invitation_id, user_id)
        await accepted.wait()
        return locked

    monkeypatch.setattr(InvitationRepository, "lock_project_for_accept", wait_for_202)
    monkeypatch.setattr(UnitOfWork, "commit", pause)
    event.listen(engine.sync_engine, "before_cursor_execute", observe)
    try:
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            deletion = group.create_task(
                client.request(
                    "DELETE",
                    f"/api/v1/projects/{pid}",
                    headers=owner.headers,
                    json={"confirm_slug": "shop"},
                )
            )
            await ready.wait()
            answer = group.create_task(client.post(url, headers=guest.headers))
            await submitted.wait()
            holder, waiter = backends
            observer = await db.scalar(text("SELECT pg_backend_pid()"))
            assert len({observer, holder, waiter}) == 3
            blockers = text("SELECT pg_blocking_pids(:pid)")
            while await db.scalar(blockers, {"pid": waiter}) != [holder]:
                assert not answer.done()
            if expires:
                clock.now.return_value = deadline
            # Каскад должен иметь возможность захватить приглашение, пока accept ждёт проект.
            unlocked = await db.scalar(
                select(Invitation.id).where(Invitation.id == iid).with_for_update(skip_locked=True)
            )
            await db.rollback()
            release.set()
            assert (await deletion).status_code == 202
            messages = set(await db.scalars(select(outbox.c.message_id)))
            accepted.set()
        retry = await client.post(url, headers=guest.headers)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", observe)

    assert unlocked == iid
    expected = (410, "invitation.gone") if expires else (404, "invitation.not_found")
    for response in (answer.result(), retry):
        assert (response.status_code, response.json()["error"]["code"]) == expected
    assert writes == []
    assert set(await db.scalars(select(outbox.c.message_id))) == messages
    assert await db.scalar(version) == before + 1
    assert await db.get(Membership, (UUID(pid), guest.user_id)) is None
    status = select(Invitation.status).where(Invitation.id == iid)
    assert await db.scalar(status) == InvitationStatus.PENDING
    added = select(outbox.c.message_id).where(
        outbox.c.body["type"].astext == "member.added",
        outbox.c.body["data"]["user_id"].astext == str(guest.user_id),
    )
    assert await db.scalar(added) is None


@pytest.mark.case(id="INVITE-005")
async def test_accept_while_waiting_for_users(
    client: AsyncClient,
    sign_in: SignIn,
    users: UsersDirectory,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, guest = await sign_in(), await sign_in()
    users.add(owner.user_id, "owner")
    users.add(guest.user_id, "guest")
    pid = (await create_project(client, owner.headers, "shop"))["id"]
    first = await invite(client, owner.headers, pid, guest.user_id, "developer")
    invitation_id = first.json()["id"]
    ready, resume = asyncio.Event(), asyncio.Event()
    lookup = UsersService.get_profiles

    async def pause(*args, **kwargs):
        ready.set()
        await resume.wait()
        return await lookup(*args, **kwargs)

    monkeypatch.setattr(UsersService, "get_profiles", pause)
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        second = group.create_task(invite(client, owner.headers, pid, guest.user_id, "developer"))
        await ready.wait()
        accepted = await client.post(
            f"/api/v1/invitations/{invitation_id}/accept", headers=guest.headers
        )
        assert accepted.status_code == 200
        messages = set(await db.scalars(select(outbox.c.message_id)))
        resume.set()
    assert second.result().status_code == 409
    assert second.result().json()["error"]["code"] == "invitation.already_member"
    assert list(await db.scalars(select(Invitation.id))) == [UUID(invitation_id)]
    assert set(await db.scalars(select(outbox.c.message_id))) == messages


@pytest.mark.case(id="INVITE-001")
async def test_invited_user_gets_letter_and_joins_by_accepting(
    client: AsyncClient, sign_in: SignIn, mailbox: Mailbox, users: UsersDirectory
) -> None:
    owner, guest = await sign_in(), await sign_in()
    users.add(owner.user_id, "yuri", "Юрий")
    users.add(guest.user_id, "oleg")
    project = await create_project(client, owner.headers, "shop")

    created = await invite(client, owner.headers, project["id"], guest.user_id, "developer")
    letter = await mailbox.next_letter()
    inbox = await client.get("/api/v1/invitations", headers=guest.headers)
    invitation_id = created.json()["id"]
    accepted = await client.post(
        f"/api/v1/invitations/{invitation_id}/accept", headers=guest.headers
    )
    again = await client.post(f"/api/v1/invitations/{invitation_id}/accept", headers=guest.headers)
    visible = await client.get(f"/api/v1/projects/{project['id']}", headers=guest.headers)
    pending = await client.get(
        f"/api/v1/projects/{project['id']}/invitations", headers=owner.headers
    )

    assert created.status_code == 201
    assert created.json()["status"] == "pending"
    assert letter["template"] == "projects.invitation"
    assert letter["to"] == "oleg@example.com"
    assert letter["params"]["inviter_name"] == "Юрий"
    assert letter["params"]["project_name"] == "Shop"
    assert letter["params"]["role_name"] == "Разработчик"
    assert users.tokens and all(token.startswith("Bearer ") for token in users.tokens)
    assert [item["id"] for item in inbox.json()["items"]] == [invitation_id]
    assert inbox.json()["items"][0]["project"]["slug"] == "shop"
    assert accepted.status_code == again.status_code == 200
    assert accepted.json()["status"] == "accepted"
    assert visible.status_code == 200
    assert pending.json()["items"] == []


@pytest.mark.case(id="INVITE-002")
async def test_invitation_is_checked_before_it_is_sent(
    client: AsyncClient,
    sign_in: SignIn,
    db: AsyncSession,
    mailbox: Mailbox,
    users: UsersDirectory,
) -> None:
    owner = await sign_in()
    admin = await sign_in()
    developer = await sign_in()
    guest = await sign_in()
    for user, name in [(owner, "yuri"), (admin, "rasul"), (developer, "daniil"), (guest, "oleg")]:
        users.add(user.user_id, name)
    project = await create_project(client, owner.headers, "shop")
    await add_member(db, project["id"], admin.user_id, BuiltinRole.ADMIN)
    await add_member(db, project["id"], developer.user_id, BuiltinRole.DEVELOPER)
    pid = project["id"]

    first = await invite(client, owner.headers, pid, guest.user_id, "viewer")
    await mailbox.next_letter()
    duplicate = await invite(client, owner.headers, pid, guest.user_id, "viewer")
    member = await invite(client, owner.headers, pid, developer.user_id, "viewer")
    unknown_user = await invite(client, owner.headers, pid, uuid7(), "viewer")
    unknown_role = await invite(client, owner.headers, pid, guest.user_id, "boss")
    by_developer = await invite(client, developer.headers, pid, guest.user_id, "viewer")
    owner_by_admin = await invite(client, admin.headers, pid, guest.user_id, "owner")

    def code(response: Response) -> tuple[int, str]:
        return response.status_code, response.json()["error"]["code"]

    assert first.status_code == 201
    assert code(duplicate) == (409, "invitation.already_pending")
    assert code(member) == (409, "invitation.already_member")
    assert code(unknown_user) == (422, "invitation.user_invalid")
    assert code(unknown_role) == (422, "invitation.role_invalid")
    assert code(by_developer) == (403, "access.permission_denied")
    assert code(owner_by_admin) == (403, "access.role_not_grantable")
    assert await mailbox.is_empty()


@pytest.mark.case(id="INVITE-003")
@pytest.mark.parametrize("action", ["accept", "decline"])
async def test_answered_revoked_and_expired_invitations_are_final(
    client: AsyncClient,
    sign_in: SignIn,
    db: AsyncSession,
    mailbox: Mailbox,
    users: UsersDirectory,
    action: str,
) -> None:
    owner = await sign_in()
    guest = await sign_in()
    stranger = await sign_in()
    users.add(owner.user_id, "yuri")
    users.add(guest.user_id, "oleg")
    project = await create_project(client, owner.headers, "shop")
    pid = project["id"]

    base = f"/api/v1/projects/{pid}"
    avatar = f"{base}/avatar"
    assert (await client.put(avatar + "?body=a", headers=owner.headers)).status_code == 204
    declined_id = (await invite(client, owner.headers, pid, guest.user_id, "viewer")).json()["id"]
    inbox = await client.get("/api/v1/invitations", headers=guest.headers)
    assert "X-Amz-Signature=" in inbox.json()["items"][0]["project"]["avatar_url"]
    assert (await client.get(avatar, headers=guest.headers)).content == b"a"
    assert (await client.get(avatar, headers=stranger.headers)).status_code == 404
    assert (await client.get(base, headers=guest.headers)).status_code == 404
    foreign = await client.post(
        f"/api/v1/invitations/{declined_id}/accept", headers=stranger.headers
    )
    declined = await client.post(
        f"/api/v1/invitations/{declined_id}/decline", headers=guest.headers
    )
    declined_again = await client.post(
        f"/api/v1/invitations/{declined_id}/decline", headers=guest.headers
    )
    accept_declined = await client.post(
        f"/api/v1/invitations/{declined_id}/accept", headers=guest.headers
    )

    assert (await client.get(avatar, headers=guest.headers)).status_code == 404
    revoked_id = (await invite(client, owner.headers, pid, guest.user_id, "viewer")).json()["id"]
    revoked = await client.delete(
        f"/api/v1/projects/{pid}/invitations/{revoked_id}", headers=owner.headers
    )
    accept_revoked = await client.post(
        f"/api/v1/invitations/{revoked_id}/accept", headers=guest.headers
    )

    assert (await client.get(avatar, headers=guest.headers)).status_code == 404
    expired_id = (await invite(client, owner.headers, pid, guest.user_id, "viewer")).json()["id"]
    await db.execute(
        update(Invitation)
        .where(Invitation.id == UUID(expired_id))
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()
    inbox = await client.get("/api/v1/invitations", headers=guest.headers)
    assert (await client.get(avatar, headers=guest.headers)).status_code == 404
    expired_url = f"/api/v1/invitations/{expired_id}/{action}"
    for _ in range(2):
        expired = await client.post(expired_url, headers=guest.headers)
        assert expired.status_code == 410
        assert expired.json()["error"]["code"] == "invitation.gone"
        status = select(Invitation.status).where(Invitation.id == UUID(expired_id))
        assert await db.scalar(status) == InvitationStatus.EXPIRED
    fresh = await invite(client, owner.headers, pid, guest.user_id, "viewer")

    assert foreign.status_code == 404
    assert declined.status_code == declined_again.status_code == 204
    assert accept_declined.status_code == 410
    assert revoked.status_code == 204
    assert accept_revoked.status_code == 410
    assert inbox.json()["items"] == []
    assert fresh.status_code == 201


@pytest.mark.case(id="INVITE-004")
async def test_users_outage_blocks_invitation_but_lost_letter_does_not(
    client: AsyncClient, sign_in: SignIn, mailbox: Mailbox, users: UsersDirectory
) -> None:
    owner = await sign_in()
    guest = await sign_in()
    users.add(owner.user_id, "yuri")
    users.add(guest.user_id, "oleg")
    project = await create_project(client, owner.headers, "shop")

    users.available = False
    outage = await invite(client, owner.headers, project["id"], guest.user_id, "viewer")
    users.available = True
    await mailbox.detach()
    without_letter = await invite(client, owner.headers, project["id"], guest.user_id, "viewer")
    inbox = await client.get("/api/v1/invitations", headers=guest.headers)

    assert outage.status_code == 503
    assert outage.json()["error"]["code"] == "users.unavailable"
    assert without_letter.status_code == 201
    assert len(inbox.json()["items"]) == 1
