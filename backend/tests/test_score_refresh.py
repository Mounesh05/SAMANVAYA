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


@pytest.mark.anyio
async def test_completions_during_a_refresh_coalesce_into_one_more_run():
    import asyncio
    gate = asyncio.Event()
    calls = []

    async def slow(employee_id):
        calls.append(employee_id)
        if len(calls) == 1:
            await gate.wait()

    with patch.object(ps, "_refresh_once", slow):
        first = asyncio.create_task(ps.refresh_score_after_done("E1"))
        await asyncio.sleep(0)
        await ps.refresh_score_after_done("E1")  # three Dones while the first run is busy
        await ps.refresh_score_after_done("E1")
        gate.set()
        await first
    assert calls == ["E1", "E1"]
