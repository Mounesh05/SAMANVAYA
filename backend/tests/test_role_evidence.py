"""Role evidence: each role is credited for its own kind of work, against the work that was there."""

from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from core import database

pytestmark = pytest.mark.anyio
Q3 = (datetime(2026, 7, 1), datetime(2026, 10, 1))
AT = "2026-08-01T10:00:00+00:00"


def move(item, before, after, by, at=AT):
    return {"item_id": item, "item_type": "task", "from_status": before, "to_status": after, "changed_by": by, "created_at": at}


@pytest.fixture
async def db(mock_db, monkeypatch):
    for module in ("core.database", "repositories.pr_repository", "repositories.task_repository"):
        monkeypatch.setattr(f"{module}.col", lambda name: mock_db[name])
    await mock_db.projects.insert_one({"id": "P", "org_id": "O"})
    await mock_db.users.insert_many([
        {"employee_id": key, "role": role, "org_id": "O", "project_ids": ["P"], "is_active": True, "github_username": login}
        for key, role, login in (("D1", "DEVELOPER", "dee"), ("D2", "DEVELOPER", "dan"), ("Q1", "QA", None), ("Q2", "QA", None),
                                 ("OPS", "DEVOPS", None), ("L", "LEAD", "lee"))])
    await mock_db.tasks.insert_many([
        {"id": f"T{n}", "project_id": "P", "assignee_id": who, "status": "done", "created_at": AT, "completed_at": AT}
        for n, who in enumerate(["D1", "D1", "D1", "D2", "Q1"], start=1)])
    return mock_db


async def collect(person, role, reviews=()):
    from intelligence.developer_data_aggregator import DeveloperDataAggregator
    source = DeveloperDataAggregator()
    source.github_client.get_pr_reviews = reviews if isinstance(reviews, AsyncMock) else AsyncMock(return_value=list(reviews))
    return await source.collect_role_evidence(person, role, *Q3)


async def test_qa_sign_offs_count_once_per_item_never_own_work_and_are_shared_between_peers(db):
    await db.transitions.insert_many([
        move("T1", "review", "changes_requested", "Q1"), move("T1", "review", "done", "Q1"),  # one item
        move("T2", "review", "done", "Q1"), move("T3", "review", "done", "Q1"),
        move("T5", "review", "done", "Q1"),                                                   # Q1's own task
        move("T4", "review", "done", "Q2"),
        move("T4", "review", "done", "Q1", at="2026-05-01T00:00:00+00:00"),                   # last quarter
        move("OTHER", "review", "done", "Q1"),                                                # another project
    ])
    assert (await collect("Q1", "QA"))["sign_offs"] == {"done": 3, "available": 2}  # 4 items, 2 QA
    assert (await collect("Q2", "QA"))["sign_offs"] == {"done": 1, "available": 2}


async def test_qa_testing_counts_distinct_cases_and_defects_someone_else_fixed(db):
    await db.qa_test_cases.insert_many([{"id": f"C{n}", "project_id": "P"} for n in range(20)])
    await db.qa_test_executions.insert_many([
        {"id": str(n), "project_id": "P", "test_case_id": case, "executed_by": "Q1", "executed_at": AT}
        for n, case in enumerate(["C1", "C1", "C2"])])
    await db.qa_defects.insert_many([
        {"id": "real", "project_id": "P", "reporter_id": "Q1", "history": [{"status": "FIXED", "actor_id": "D1", "at": AT}]},
        {"id": "self", "project_id": "P", "reporter_id": "Q1", "history": [{"status": "FIXED", "actor_id": "Q1", "at": AT}]},
        {"id": "open", "project_id": "P", "reporter_id": "Q1", "history": [{"status": "OPEN", "actor_id": "Q1", "at": AT}]}])
    assert (await collect("Q1", "QA"))["testing"] == {"done": 4, "available": 10, "count": 3}


async def test_devops_incidents_and_release_decisions(db):
    def incident(key, **extra):
        return {"id": key, "project_id": "P", "status": "resolved", "resolved_at": AT, "created_at": AT, "reporter_id": "D1", **extra}
    await db.incidents.insert_many([
        incident("assigned", assignee_id="OPS"),
        incident("resolver", timeline=[{"by": "OPS", "action": "resolved"}]),
        incident("alone", reporter_id="OPS", timeline=[{"by": "OPS", "action": "reported"}, {"by": "OPS", "action": "resolved"}]),
        incident("developer", assignee_id="D2")])
    await db.release_decisions.insert_many([
        {"project_id": "P", "task_id": task, "record": {"decision": decision, "actor_id": who, "recorded_at": AT}}
        for task, decision, who in (("T1", "verify_qa", "Q1"), ("T1", "hold", "OPS"), ("T1", "approve", "OPS"), ("T2", "verify_qa", "Q1"))])
    found = await collect("OPS", "DEVOPS")
    assert found["incidents"] == {"done": 2, "available": 2}
    assert found["release_decisions"] == {"done": 1, "available": 2}  # T2 was verified and never decided
    assert found["delivery"] == {"done": 0, "available": 0}


async def test_lead_gets_credit_for_merging_signing_off_and_unblocking_others(db):
    await db.pull_requests.insert_one({"project_id": "P", "org_id": "O", "repo_id": "o/r", "pr_number": 1, "status": "merged",
        "author_login": "dee", "merged_by_login": "lee", "created_at": AT, "merged_at": AT})
    await db.transitions.insert_many([
        move("T1", "review", "done", "L"),
        move("T2", "in_progress", "blocked", "D1", at="2026-08-01T08:00:00+00:00"), move("T2", "blocked", "in_progress", "L"),
        move("T3", "in_progress", "blocked", "L", at="2026-08-01T08:00:00+00:00"), move("T3", "blocked", "in_progress", "L")])
    found = await collect("L", "LEAD")
    assert found["reviews"] == {"done": 2, "available": 2}
    assert found["unblocking"] == {"done": 1, "available": 1}  # not the block the Lead set
    assert found["team_delivery"]["count"] == 5 and found["team_delivery"]["done"] == pytest.approx(5 / 3)


async def test_developer_code_needs_a_teammate_and_split_prs_are_one_piece_of_work(db):
    base = {"project_id": "P", "org_id": "O", "repo_id": "o/r", "status": "merged", "author_login": "dee", "created_at": AT, "merged_at": AT}
    await db.pull_requests.insert_many([
        {**base, "pr_number": 1, "title": "TSK-0000000A part 1", "merged_by_login": "lee"},
        {**base, "pr_number": 2, "title": "TSK-0000000A part 2", "merged_by_login": "lee"},
        {**base, "pr_number": 3, "title": "Unreviewed", "merged_by_login": "dee"}])
    found = await collect("D1", "DEVELOPER")
    assert found["reviewed_code"] == {"done": 1, "available": 3}
    assert found["delivery"] == {"done": 3, "available": 3}
    approved = await collect("D1", "DEVELOPER", [{"user": {"login": "dan"}, "state": "APPROVED", "submitted_at": AT}])
    assert approved["reviewed_code"]["done"] == 2
    down = await collect("D1", "DEVELOPER", AsyncMock(side_effect=RuntimeError("GitHub down")))
    assert down["reviewed_code"] is None  # unknown, never zero
    # Dan reviewed all three; the share is split between the three people who can review.
    dan = await collect("D2", "DEVELOPER", [{"user": {"login": "dan"}, "state": "APPROVED", "submitted_at": AT}])
    assert dan["code_reviews"] == {"done": 3, "available": 1}


async def test_waiting_work_counts_only_after_two_days_and_only_this_quarter(db):
    from datetime import timedelta, timezone
    from intelligence.developer_data_aggregator import DeveloperDataAggregator
    now = datetime.now(timezone.utc)
    period = (now - timedelta(days=30)).replace(tzinfo=None), (now + timedelta(days=30)).replace(tzinfo=None)
    old, new = (now - timedelta(days=5)).isoformat(), (now - timedelta(hours=1)).isoformat()
    await db.tasks.update_many({"id": {"$in": ["T1", "T2"]}}, {"$set": {"status": "review", "completed_at": None}})
    await db.transitions.insert_many([move("T1", "in_progress", "review", "D1", at=old), move("T2", "in_progress", "review", "D1", at=new)])
    found = await DeveloperDataAggregator().collect_role_evidence("Q1", "QA", *period)
    assert found["sign_offs"] == {"done": 0, "available": 1}  # ceil(1 waiting / 2 QA)
    assert (await collect("Q1", "QA"))["sign_offs"] == {"done": 0, "available": 0}
