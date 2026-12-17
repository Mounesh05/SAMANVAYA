"""A task reaching Done recomputes its assignee's current-quarter credit (engineers only)."""
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from domain.services import performance_service as ps


def test_current_quarter_and_bounds_agree():
    assert ps.current_quarter(datetime(2026, 12, 5)) == "2026-Q4"
    assert ps.quarter_bounds("2026-Q4") == (datetime(2026, 10, 1), datetime(2027, 1, 1))


@pytest.mark.anyio
@pytest.mark.parametrize("user,called", [
    ({"org_id": "ORG", "role": "DEVELOPER"}, True),
    ({"org_id": "ORG", "role": "PM"}, False),
    (None, False),
])
async def test_refresh_only_scores_engineers(user, called):
    users = MagicMock(find_one=AsyncMock(return_value=user))
    evaluate = AsyncMock(side_effect=RuntimeError("never raised to the caller"))
    with patch("core.database.col", return_value=users), patch.object(ps, "evaluate_for_period", evaluate):
        await ps.refresh_score_after_done("E1")
    assert evaluate.await_count == int(called)
    if called:
        assert evaluate.await_args.args[:2] == ("ORG", "E1")


@pytest.fixture
def queue(mock_db, monkeypatch):
    from domain.services import score_refresh_queue as q
    monkeypatch.setattr(q, "col", lambda name: mock_db[name])
    return q


@pytest.mark.anyio
async def test_completions_coalesce_and_a_completion_mid_run_runs_once_more(queue):
    for _ in range(3):
        await queue.enqueue("E1")
    calls = []

    async def refresh(employee_id):
        calls.append(employee_id)
        if len(calls) == 1:
            await queue.enqueue("E1")  # another task finished while this run was busy

    with patch.object(ps, "refresh_score_after_done", refresh):
        assert await queue.process_due_jobs() == 2
    assert calls == ["E1", "E1"]


@pytest.mark.anyio
async def test_a_running_job_is_not_claimed_twice_but_an_expired_lease_is_reclaimed(queue):
    from datetime import datetime, timedelta, timezone
    await queue.enqueue("E1")
    first = await queue.claim()
    assert first and await queue.claim() is None  # a second worker gets nothing
    later = datetime.now(timezone.utc) + queue.LEASE + timedelta(seconds=1)
    reclaimed = await queue.claim(later)  # the first worker died without releasing
    assert reclaimed["employee_id"] == "E1" and reclaimed["claim"] != first["claim"]


@pytest.mark.anyio
async def test_a_failed_refresh_releases_the_job(queue):
    await queue.enqueue("E1")
    with patch.object(ps, "refresh_score_after_done", AsyncMock(side_effect=RuntimeError("boom"))):
        with pytest.raises(RuntimeError):
            await queue.process_due_jobs()
    job = await queue._jobs().find_one({"employee_id": "E1"})
    assert job["claim"] is None and job["lease_until"] is None
