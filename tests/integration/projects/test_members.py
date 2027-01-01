import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import pytest
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.access.service import ProjectAccess
from src.core.db.db import engine
from src.core.db.enums import BuiltinRole
from src.core.db.models import Membership, Project, Role, outbox
from src.core.project_deletion import ProjectCleanup
from src.core.security.dto import CurrentUser
from src.main import container
from tests.integration.conftest import Mailbox, SignIn, UsersDirectory
from tests.integration.projects.test_projects import create_project
from tests.support.members import add_member


@pytest.mark.case(id="MEMBER-016")
@pytest.mark.parametrize("operation", ["transfer", "change", "remove", "leave", "cascade"])
async def test_member_write_after_deletion(
    client: AsyncClient,
    sign_in: SignIn,
    db: AsyncSession,
    mailbox: Mailbox,
    users: UsersDirectory,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    owner, admin = await sign_in(), await sign_in()
    users.add(admin.user_id, "admin")
    users.add(owner.user_id, "owner")
    project = await create_project(client, owner.headers, "shop")
    pid = UUID(project["id"])
    base = f"/api/v1/projects/{pid}"
    await add_member(db, project["id"], admin.user_id, BuiltinRole.ADMIN)
    version = select(Project.acl_version).where(Project.id == pid)
    roles = select(Membership.user_id, Membership.role_id).where(Membership.project_id == pid)
    before = await db.scalar(version)
    assert before is not None
    original = set(await db.execute(roles))
    checked, resume = asyncio.Event(), asyncio.Event()
    permissions = ProjectAccess.member_permissions

    async def pause(access: ProjectAccess, project_id: UUID, user: CurrentUser) -> frozenset[str]:
        result = await permissions(access, project_id, user)
        checked.set()
        await resume.wait()
        return result

    monkeypatch.setattr(ProjectAccess, "member_permissions", pause)
    path = f"{base}/members/{admin.user_id}"
    if operation in ("transfer", "cascade"):
        write = client.post(
            f"{base}/transfer",
            json={"new_owner_user_id": str(admin.user_id)},
            headers=owner.headers,
        )
    elif operation == "change":
        write = client.patch(path, json={"role": "viewer"}, headers=owner.headers)
    else:
        write = client.delete(
            path, headers=admin.headers if operation == "leave" else owner.headers
        )
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        pending = group.create_task(write)
        await checked.wait()
        deletion = await client.request(
            "DELETE", base, json={"confirm_slug": "shop"}, headers=owner.headers
        )
        assert deletion.status_code == 202
        if operation == "cascade":
            state = deletion.json()
            for item in state["participants"]:
                async with container() as scope:
                    cleanup = await scope.get(ProjectCleanup)
                    await cleanup.accept(pid, state["lifecycle_version"], item["service"])
        resume.set()
    after = await db.scalar(version)
    remaining = set(await db.execute(roles))
    cascade = operation == "cascade"
    assert (
        pending.result().status_code,
        None if after is None else after - before,
        remaining == (set() if cascade else original),
        await mailbox.is_empty(),
    ) == (404, None if cascade else 1, True, True)
    assert pending.result().json()["error"]["code"] == "project.not_found"
    removed = select(outbox.c.message_id).where(outbox.c.body["type"].astext == "member.removed")
    assert await db.scalar(removed) is None


@pytest.mark.case(id="MEMBER-017")
async def test_transfer_before_deletion(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession, users: UsersDirectory
) -> None:
    owner, admin = await sign_in(), await sign_in()
    project = await create_project(client, owner.headers, "shop")
    other = await create_project(client, owner.headers, "other")
    pid = UUID(project["id"])
    base = f"/api/v1/projects/{pid}"
    for item in (project, other):
        await add_member(db, item["id"], admin.user_id, BuiltinRole.ADMIN)
    await db.execute(select(Membership).where(Membership.project_id == pid).with_for_update())
    members, deleting = asyncio.Event(), asyncio.Event()

    def observe(_conn: object, _cursor: object, statement: str, *args: object) -> None:
        if "FOR UPDATE" in statement:
            if "FROM memberships" in statement:
                members.set()
            elif "FROM projects" in statement and members.is_set():
                deleting.set()

    event.listen(engine.sync_engine, "before_cursor_execute", observe)
    try:
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            transfer = group.create_task(
                client.post(
                    f"{base}/transfer",
                    json={"new_owner_user_id": str(admin.user_id)},
                    headers=owner.headers,
                )
            )
            await members.wait()
            deletion = group.create_task(
                client.request("DELETE", base, json={"confirm_slug": "shop"}, headers=owner.headers)
            )
            await deleting.wait()
            independent = await client.patch(
                f"/api/v1/projects/{other['id']}/members/{admin.user_id}",
                json={"role": "viewer"},
                headers=owner.headers,
            )
            await db.commit()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", observe)
    assert independent.status_code == 200
    assert transfer.result().status_code == 204
    assert deletion.result().status_code == 403
    current = await client.get(f"{base}/my-permissions", headers=admin.headers)
    assert current.json()["role"] == "owner"


@pytest.mark.case(id="MEMBER-015")
async def test_two_transfers_from_one_owner(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession, users: UsersDirectory
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    base = f"/api/v1/projects/{project['id']}"
    candidates = [uuid7(), uuid7()]
    for candidate in candidates:
        await add_member(db, project["id"], candidate, BuiltinRole.ADMIN)
    before = (await client.get(f"{base}/my-permissions", headers=owner.headers)).json()
    await db.execute(select(Project).where(Project.id == UUID(project["id"])).with_for_update())
    waiting = asyncio.Event()
    attempts = 0

    def observe(_conn: object, _cursor: object, statement: str, *args: object) -> None:
        nonlocal attempts
        if "FROM projects" in statement and "FOR UPDATE" in statement:
            attempts += 1
            if attempts == 2:
                waiting.set()

    event.listen(engine.sync_engine, "before_cursor_execute", observe)
    try:
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            tasks = [
                group.create_task(
                    client.post(
                        f"{base}/transfer",
                        json={"new_owner_user_id": str(candidate)},
                        headers=owner.headers,
                    )
                )
                for candidate in candidates
            ]
            await waiting.wait()
            await db.commit()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", observe)
    statuses = [task.result().status_code for task in tasks]
    assert sorted(statuses) == [204, 403]
    members = (await client.get(f"{base}/members", headers=owner.headers)).json()
    owners = [row["user_id"] for row in members["items"] if row["role"]["key"] == "owner"]
    assert owners == [str(candidates[statuses.index(204)])]
    after = (await client.get(f"{base}/my-permissions", headers=owner.headers)).json()
    assert after["acl_version"] == before["acl_version"] + 1


@pytest.mark.case(id="MEMBER-014")
async def test_member_order_across_roles_and_equal_join_times(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner = await sign_in()
    project = await create_project(client, owner.headers, "shop")
    project_id = UUID(project["id"])
    role_ids = {role.key: role.id for role in await db.scalars(select(Role))}
    early = datetime(2026, 1, 1, tzinfo=UTC)
    late = early + timedelta(days=1)
    first, second, third = uuid7(), uuid7(), uuid7()
    expected = [(second, "viewer", early), (third, "admin", early), (first, "viewer", late)]
    for user_id, key, joined in reversed(expected):
        db.add(
            Membership(
                project_id=project_id, user_id=user_id, role_id=role_ids[key], created_at=joined
            )
        )
    await db.commit()

    base = f"/api/v1/projects/{project_id}"
    roles = (await client.get(f"{base}/roles", headers=owner.headers)).json()["items"]
    by_key = {role["key"]: role for role in roles}
    members = (await client.get(f"{base}/members", headers=owner.headers)).json()["items"]
    assert len(members) == 4
    for member, (user_id, key, joined) in zip(members[:3], expected, strict=True):
        assert member["user_id"] == str(user_id)
        assert member["role"] == by_key[key]
        assert datetime.fromisoformat(member["joined_at"]) == joined
    assert members[-1]["user_id"] == str(owner.user_id)


@pytest.mark.case(id="MEMBER-001")
async def test_roles_are_changed_only_within_own_permissions(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner, admin, developer = await sign_in(), await sign_in(), await sign_in()
    project = await create_project(client, owner.headers, "shop")
    base = f"/api/v1/projects/{project['id']}"
    await add_member(db, project["id"], admin.user_id, BuiltinRole.ADMIN)
    await add_member(db, project["id"], developer.user_id, BuiltinRole.DEVELOPER)

    roles = await client.get(f"{base}/roles", headers=developer.headers)
    members = await client.get(f"{base}/members", headers=developer.headers)
    by_developer = await client.patch(
        f"{base}/members/{admin.user_id}", json={"role": "viewer"}, headers=developer.headers
    )
    own = await client.patch(
        f"{base}/members/{admin.user_id}", json={"role": "viewer"}, headers=admin.headers
    )
    admin_on_owner = await client.patch(
        f"{base}/members/{owner.user_id}", json={"role": "viewer"}, headers=admin.headers
    )
    admin_grants_owner = await client.patch(
        f"{base}/members/{developer.user_id}", json={"role": "owner"}, headers=admin.headers
    )
    unknown = await client.patch(
        f"{base}/members/{developer.user_id}", json={"role": "boss"}, headers=admin.headers
    )
    demoted = await client.patch(
        f"{base}/members/{developer.user_id}", json={"role": "viewer"}, headers=admin.headers
    )

    assert [role["key"] for role in roles.json()["items"]] == [
        "owner",
        "admin",
        "developer",
        "viewer",
    ]
    assert {m["user_id"]: m["role"]["key"] for m in members.json()["items"]} == {
        str(owner.user_id): "owner",
        str(admin.user_id): "admin",
        str(developer.user_id): "developer",
    }
    assert by_developer.status_code == 403
    assert by_developer.json()["error"]["code"] == "access.permission_denied"
    assert own.status_code == 422
    assert own.json()["error"]["code"] == "member.own_role"
    assert admin_on_owner.status_code == admin_grants_owner.status_code == 403
    assert admin_on_owner.json()["error"]["code"] == "access.role_not_grantable"
    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "member.role_invalid"
    assert demoted.status_code == 200
    assert demoted.json()["role"]["key"] == "viewer"


@pytest.mark.case(id="MEMBER-002")
async def test_last_owner_stays_and_members_can_leave(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner, second, developer = await sign_in(), await sign_in(), await sign_in()
    project = await create_project(client, owner.headers, "shop")
    base = f"/api/v1/projects/{project['id']}/members"
    await add_member(db, project["id"], developer.user_id, BuiltinRole.DEVELOPER)

    alone = await client.delete(f"{base}/{owner.user_id}", headers=owner.headers)
    left = await client.delete(f"{base}/{developer.user_id}", headers=developer.headers)
    await add_member(db, project["id"], second.user_id, BuiltinRole.OWNER)
    demoted = await client.patch(
        f"{base}/{owner.user_id}", json={"role": "admin"}, headers=second.headers
    )
    last = await client.patch(
        f"{base}/{second.user_id}", json={"role": "admin"}, headers=owner.headers
    )
    gone = await client.get(f"/api/v1/projects/{project['id']}", headers=developer.headers)

    assert alone.status_code == 422
    assert alone.json()["error"]["code"] == "member.last_owner"
    assert left.status_code == 204
    assert gone.status_code == 404
    assert demoted.status_code == 200
    assert last.status_code == 403


@pytest.mark.case(id="MEMBER-010")
async def test_my_permissions_returns_role_and_permissions(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner, viewer = await sign_in(), await sign_in()
    project = await create_project(client, owner.headers, "shop")
    base = f"/api/v1/projects/{project['id']}"
    await add_member(db, project["id"], viewer.user_id, BuiltinRole.VIEWER)

    owner_perms = await client.get(f"{base}/my-permissions", headers=owner.headers)
    viewer_perms = await client.get(f"{base}/my-permissions", headers=viewer.headers)
    outsider = await sign_in()
    denied = await client.get(f"{base}/my-permissions", headers=outsider.headers)

    assert owner_perms.status_code == 200
    assert owner_perms.json()["role"] == "owner"
    assert "ownership.manage" in owner_perms.json()["permissions"]
    assert viewer_perms.status_code == 200
    assert viewer_perms.json()["role"] == "viewer"
    assert viewer_perms.json()["permissions"] == ["project.read", "report.read"]
    assert denied.status_code == 404
    assert denied.json()["error"]["code"] == "project.not_found"


@pytest.mark.case(id="MEMBER-011")
async def test_ownership_is_transferred_and_previous_owner_becomes_admin(
    client: AsyncClient,
    sign_in: SignIn,
    db: AsyncSession,
    mailbox: Mailbox,
    users: UsersDirectory,
) -> None:
    owner, admin = await sign_in(), await sign_in()
    users.add(owner.user_id, "yuri", "Юрий")
    users.add(admin.user_id, "oleg", "Олег")
    project = await create_project(client, owner.headers, "shop")
    base = f"/api/v1/projects/{project['id']}"
    await add_member(db, project["id"], admin.user_id, BuiltinRole.ADMIN)

    permissions = f"{base}/my-permissions"
    before = (await client.get(permissions, headers=owner.headers)).json()
    transferred = await client.post(
        f"{base}/transfer",
        json={"new_owner_user_id": str(admin.user_id)},
        headers=owner.headers,
    )
    letter = await mailbox.next_letter()
    members = await client.get(f"{base}/members", headers=owner.headers)

    assert transferred.status_code == 204
    for user, role in ((owner, "admin"), (admin, "owner")):
        after = (await client.get(permissions, headers=user.headers)).json()
        assert after["role"] == role
        assert after["acl_version"] == before["acl_version"] + 1
    role_events = select(outbox.c.body).where(outbox.c.body["type"].astext == "member.role_changed")
    assert await db.scalar(role_events) is None
    assert {m["user_id"]: m["role"]["key"] for m in members.json()["items"]} == {
        str(owner.user_id): "admin",
        str(admin.user_id): "owner",
    }
    assert letter["template"] == "projects.owner_transferred"
    assert letter["to"] == "oleg@example.com"
    assert letter["params"]["project_name"] == "Shop"
    assert letter["params"]["previous_owner_name"] == "Юрий"


@pytest.mark.case(id="MEMBER-012")
async def test_transfer_rejects_non_owner_and_self(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner, admin = await sign_in(), await sign_in()
    project = await create_project(client, owner.headers, "shop")
    base = f"/api/v1/projects/{project['id']}"
    await add_member(db, project["id"], admin.user_id, BuiltinRole.ADMIN)

    by_admin = await client.post(
        f"{base}/transfer",
        json={"new_owner_user_id": str(admin.user_id)},
        headers=admin.headers,
    )
    to_self = await client.post(
        f"{base}/transfer",
        json={"new_owner_user_id": str(owner.user_id)},
        headers=owner.headers,
    )

    assert by_admin.status_code == 403
    assert by_admin.json()["error"]["code"] == "access.permission_denied"
    assert to_self.status_code == 422
    assert to_self.json()["error"]["code"] == "member.own_role"


@pytest.mark.case(id="MEMBER-013")
async def test_owner_cannot_be_assigned_or_invited_directly(
    client: AsyncClient, sign_in: SignIn, db: AsyncSession
) -> None:
    owner, admin = await sign_in(), await sign_in()
    project = await create_project(client, owner.headers, "shop")
    base = f"/api/v1/projects/{project['id']}"
    await add_member(db, project["id"], admin.user_id, BuiltinRole.ADMIN)

    changed = await client.patch(
        f"{base}/members/{admin.user_id}", json={"role": "owner"}, headers=owner.headers
    )
    invited = await client.post(
        f"{base}/invitations",
        json={"user_id": str(admin.user_id), "role": "owner"},
        headers=owner.headers,
    )

    assert changed.status_code == 422
    assert changed.json()["error"]["code"] == "member.owner_transfer_required"
    assert invited.status_code in (409, 422)
    if invited.status_code == 422:
        assert invited.json()["error"]["code"] == "invitation.owner_transfer_required"
