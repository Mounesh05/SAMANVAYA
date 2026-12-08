"""Sprint-risk access and counting, simultaneous changes, complete status history,
and algorithm results that say "unknown" instead of guessing."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from api.routes import intelligence
from core import database
from domain.services.sprint_service import SprintService, SprintStatusConflict
from domain.services.workflow_service import WorkflowService
from intelligence.algorithms import semantic
from intelligence.algorithms.discovery.service import discover_sources
from intelligence.risk_engine import RiskEngine
from repositories.sprint_repository import SprintRepository

pytestmark = pytest.mark.anyio


@pytest.fixture
def db(mock_db, monkeypatch):
    monkeypatch.setattr(database, "get_db", lambda: mock_db)
    return mock_db


def sprint(identifier="SPR-1", status="active", project="P1"):
    today = datetime.now(timezone.utc).date()
    return {"id": identifier, "name": identifier, "project_id": project, "status": status,
            "start_date": str(today - timedelta(days=1)), "end_date": str(today + timedelta(days=13)),
            "created_at": "2026-12-01T00:00:00+00:00"}


# --- sprint risk -------------------------------------------------------------

@pytest.mark.parametrize("user,expected", [
    ({"role": "LEAD", "team_id": "T1", "org_id": "ORG1"}, None),
    ({"role": "LEAD", "team_id": "T2", "org_id": "ORG1"}, 403),
    ({"role": "LEAD", "team_id": "T1", "org_id": "ORG2"}, 403),
    ({"role": "PM", "project_ids": ["OTHER"], "org_id": "ORG1"}, 403),
])
async def test_sprint_risk_needs_access_to_the_sprints_project(db, monkeypatch, user, expected):
    import core.authorization as authorization
    monkeypatch.setattr(authorization._project_repo, "col", db.projects)
    monkeypatch.setattr(intelligence.risk_engine, "sprint_repo", SprintRepository())
    analyze = AsyncMock(return_value={"risk_score": 0})
    monkeypatch.setattr(intelligence.risk_engine, "analyze_sprint", analyze)
    await db.projects.insert_one({"id": "P1", "team_id": "T1", "org_id": "ORG1"})
    await db.sprints.insert_one(sprint())
    if expected is None:
        assert await intelligence.analyze_sprint("SPR-1", data={}, user=user) == {"risk_score": 0}
        return
    with pytest.raises(HTTPException) as denied:
        await intelligence.analyze_sprint("SPR-1", data={}, user=user)
    assert denied.value.status_code == expected
    analyze.assert_not_awaited()


async def _sprint_work(db):
    await db.sprints.insert_one(sprint())
    await db.stories.insert_many([
        {"id": "S1", "sprint_id": "SPR-1", "status": "done", "points": 3},
        {"id": "S2", "sprint_id": "SPR-1", "status": "in_progress", "points": 5},
        {"id": "S3", "sprint_id": "SPR-1", "status": "blocked", "points": 2},
        {"id": "S4", "sprint_id": "SPR-1", "status": "draft", "points": 8},
    ])
    await db.tasks.insert_many([
        {"id": "T1", "story_id": "S1", "sprint_id": "SPR-1", "status": "blocked"},  # its story is finished
        {"id": "T2", "story_id": "S2", "sprint_id": "SPR-1", "status": "blocked"},
        {"id": "T3", "story_id": "S2", "status": "blocked"},                        # same story: counted once
        {"id": "T4", "story_id": "S3", "sprint_id": "SPR-1", "status": "blocked"},  # story already blocked
        {"id": "T5", "story_id": "S4", "sprint_id": "SPR-1", "status": "blocked"},  # draft is not sprint work
        {"id": "T6", "story_id": None, "sprint_id": "SPR-1", "status": "todo"},
    ])


async def test_a_blocked_task_makes_its_open_story_count_as_blocked_once(db):
    await _sprint_work(db)
    health = await SprintService().calculate_sprint_health("SPR-1")
    assert (health["total_stories"], health["blocked"], health["completed_points"]) == (4, 2, 3)
    assert "2 stories blocked" in health["risk_factors"]


async def test_a_blocked_task_without_its_own_sprint_id_still_blocks_its_story(db):
    await db.sprints.insert_one(sprint())
    await db.stories.insert_one({"id": "S2", "sprint_id": "SPR-1", "status": "in_progress", "points": 5})
    await db.tasks.insert_one({"id": "T3", "story_id": "S2", "status": "blocked"})
    assert (await SprintService().calculate_sprint_health("SPR-1"))["blocked"] == 1


async def test_the_risk_engine_counts_the_same_work_as_sprint_health(db):
    await _sprint_work(db)
    metrics = (await RiskEngine().analyze_sprint("SPR-1"))["metrics"]
    assert (metrics["total_stories"], metrics["completed_stories"], metrics["blocked_stories"],
            metrics["total_points"], metrics["completed_points"]) == (4, 1, 2, 11, 3)


# --- simultaneous changes ----------------------------------------------------

async def test_the_database_allows_one_active_sprint_per_project(db):
    repo = SprintRepository()
    await repo.ensure_indexes()
    await repo.insert(sprint("SPR-1"))
    await repo.insert(sprint("SPR-2", "planning"))
    await repo.insert(sprint("SPR-3", "planning"))
    await repo.insert(sprint("SPR-4", "active", "P2"))
    with pytest.raises(DuplicateKeyError):
        await repo.insert(sprint("SPR-5"))


async def test_losing_the_race_to_start_a_sprint_is_a_conflict(db):
    await db.sprints.insert_one(sprint(status="planning"))
    service = SprintService()
    service.sprint_repo.update_one = AsyncMock(side_effect=DuplicateKeyError("one active sprint"))
    with pytest.raises(SprintStatusConflict, match="already active"):
        await service.change_status("SPR-1", "active")


async def test_a_story_changed_meanwhile_is_not_overwritten(db):
    await db.stories.insert_one({"id": "S1", "project_id": "P1", "status": "todo"})
    service = WorkflowService()
    read = service.story_repo.find_one

    async def read_then_someone_else_moves_it(query):
        story = await read(query)
        await db.stories.update_one({"id": "S1"}, {"$set": {"status": "blocked"}})
        return story

    service.story_repo.find_one = read_then_someone_else_moves_it
    with pytest.raises(ValueError, match="changed"):
        await service.transition_story("S1", "in_progress", "U1", "User One")
    assert (await db.stories.find_one({"id": "S1"}))["status"] == "blocked"
    assert await db.transitions.count_documents({}) == 0


# --- status history ----------------------------------------------------------

@pytest.mark.parametrize("kind,collection", [("task", "tasks"), ("story", "stories")])
@pytest.mark.parametrize("broken", ["transitions", "activities"])
async def test_history_lost_after_the_status_write_is_restored(db, kind, collection, broken):
    await db[collection].insert_one({"id": "X1", "project_id": "P1", "status": "todo"})
    service = WorkflowService()
    target = service.transition_col if broken == "transitions" else service.activity_repo.col
    working, target.update_one = target.update_one, AsyncMock(side_effect=ConnectionError("database went away"))
    try:
        # The status change itself is stored, so the caller is told it worked.
        moved = await getattr(service, f"transition_{kind}")("X1", "in_progress", "U1", "User One", "start")
    finally:
        target.update_one = working
    assert moved["status"] == "in_progress" and "pending_history" not in moved
    assert await db[broken].count_documents({}) == 0

    assert await service.recover_history() == 1
    assert await service.recover_history() == 0  # nothing left, nothing doubled
    (move,) = await service.get_transition_history("X1", kind)
    assert (move["from_status"], move["to_status"], move["changed_by"], move["reason"]) == (
        "todo", "in_progress", "U1", "start")
    assert await db.activities.count_documents({"item_id": "X1", "event_type": "status_changed"}) == 1
    assert "pending_history" not in await db[collection].find_one({"id": "X1"})


async def test_a_later_change_keeps_the_history_still_waiting(db):
    await db.tasks.insert_one({"id": "X1", "project_id": "P1", "status": "todo"})
    service = WorkflowService()
    working, service._write_history = service._write_history, AsyncMock(side_effect=ConnectionError())
    await service.transition_task("X1", "in_progress", "U1", "User One")
    service._write_history = working
    await service.transition_task("X1", "blocked", "U1", "User One")
    assert [m["to_status"] for m in await service.get_transition_history("X1")] == ["in_progress", "blocked"]


# --- algorithm results -------------------------------------------------------

@pytest.mark.parametrize("source", [
    "from pkg import external\ndef f(x):\n    return external(x)\n",
    "def f(client, x):\n    return client.fetch(x)\n",
    "from pkg import external\ndef g(x):\n    return external(x)\ndef f(x):\n    return g(x)\n",
    "def f(n):\n    return 0 if n == 0 else g(n - 1)\ndef g(n):\n    return f(n)\n",
])
def test_memory_of_an_unknown_call_is_unknown(source):
    record = semantic.analyze(semantic.lower(source, "m.py", "python"), "f")
    assert record["space_complexity"] is None and record["space_status"] == "unknown"


def test_memory_stays_known_when_only_the_loop_count_is_unknown():
    source = "def f(n):\n    while n != 1:\n        n = n // 2 if n % 2 == 0 else 3 * n + 1\n    return n\n"
    record = semantic.analyze(semantic.lower(source, "m.py", "python"), "f")
    assert (record["time_complexity"], record["space_complexity"]) == (None, "O(1)")


@pytest.mark.parametrize("path,source,pattern,found", [
    ("m.py", "def f(client, x):\n    return client.sort(x)\n", "sorting_operations", False),
    ("m.py", "def f(cart, x):\n    if x not in cart:\n        cart.add(x)\n", "visited_set_tracking", False),
    ("m.py", "def f(xs):\n    ys = list(xs)\n    ys.sort()\n    return ys\n", "sorting_operations", True),
    ("m.py", "def f(xs: list[int]):\n    xs.sort()\n", "sorting_operations", True),
    ("m.py", "def f(xs):\n    return sorted(xs)\n", "sorting_operations", True),
    ("m.py", "def f(x):\n    seen = set()\n    if x not in seen:\n        seen.add(x)\n", "visited_set_tracking", True),
    ("m.py", "def f(g, n, seen):\n    if n not in seen:\n        seen.add(n)\n        for m in g[n]:\n            f(g, m, seen)\n",
     "visited_set_tracking", True),
    ("m.js", "function f(api, x) { return api.sort(x); }", "sorting_operations", False),
    ("m.js", "function f(Model, id) { return Model.find({id}); }", "collection_search", False),
    ("m.js", "function f(xs) { return [...xs].sort(); }", "sorting_operations", True),
    ("m.js", "function f(xs) { return xs.filter(x => x > 1); }", "collection_filtering", True),
    ("m.ts", "function f(xs: number[]) { xs.sort(); }", "sorting_operations", True),
])
async def test_a_method_name_alone_does_not_set_the_label(path, source, pattern, found):
    (function,) = [f for f in (await discover_sources({path: source}, "R1")).functions if f.name == "f"]
    assert (pattern in {p.kind for p in function.detected_patterns}) is found


# --- large GitHub IDs --------------------------------------------------------

def test_ids_above_32_bits_are_read_back_as_plain_int():
    """BSON returns them as Int64, which strict ``type(x) is int`` evidence checks rejected."""
    import bson
    stored = bson.encode({"artifact": {"artifact_id": 16148197666}, "runs": [48018313237]})
    read = bson.decode(stored, database.get_client().codec_options)
    assert type(read["artifact"]["artifact_id"]) is int and type(read["runs"][0]) is int
