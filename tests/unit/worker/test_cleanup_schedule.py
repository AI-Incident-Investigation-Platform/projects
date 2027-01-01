import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.core.project_deletion import ProjectCleanup
from src.worker import runner


@pytest.mark.case(id="PROJECTS-DELETION-006")
async def test_busy_cleanup_schedule(monkeypatch: pytest.MonkeyPatch) -> None:
    uow = AsyncMock()
    due = datetime.now(UTC)
    uow.deletions.deadlines.return_value = (due, None)
    claim = uow.deletions.claim_retry
    claim.return_value = None
    container = MagicMock()
    scope = container.return_value
    scope.__aenter__.return_value.get = AsyncMock(return_value=ProjectCleanup(uow))
    schedule = AsyncMock()
    monkeypatch.setattr(runner, "run_scheduled", schedule)
    await runner.run_cleanup_maintenance(container, asyncio.Event(), asyncio.Event())
    assert schedule.await_args is not None
    process = schedule.await_args.args[2]

    assert [await process() for _ in range(6)] == [0.01, 0.02, 0.04, 0.08, 0.1, 0.1]
    assert claim.await_count == uow.commit.await_count == scope.__aexit__.await_count == 6
    row = MagicMock(participants={"content": {"status": "pending", "attempts": 1}})
    claim.return_value = row
    publish = AsyncMock()
    monkeypatch.setattr(ProjectCleanup, "_publish", publish)
    assert await process() == 0
    publish.assert_awaited_once_with(row, ["content"])
    claim.return_value = None
    assert await process() == 0.01
    uow.deletions.deadlines.return_value = (None, None)
    assert await process() is None
