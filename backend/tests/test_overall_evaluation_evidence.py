"""Overall (period) evaluation evidence: each person gets only their own work, in the period."""

from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from core import database

Q3 = (datetime(2026, 7, 1), datetime(2026, 10, 1))


@pytest.fixture
async def db(mock_db, monkeypatch):
    for module in ("repositories.pr_repository", "repositories.task_repository"):
        monkeypatch.setattr(f"{module}.col", lambda name: mock_db[name])
    monkeypatch.setattr(database, "col", lambda name: mock_db[name])
    await mock_db.projects.insert_one({"id": "P1", "org_id": "O1", "team_id": "T"})
    await mock_db.users.insert_many([
        {"employee_id": "DEV-A", "github_username": "alice", "team_id": "T", "org_id": "O1", "is_active": True},
        {"employee_id": "DEV-B", "github_username": "bob", "team_id": "T", "org_id": "O1", "is_active": True},
        {"employee_id": "DEV-C", "email": "", "team_id": "T", "org_id": "O1", "is_active": True},  # no GitHub identity
    ])
    pr = {"project_id": "P1", "org_id": "O1", "repo_id": "acme/shop", "status": "merged"}
    await mock_db.pull_requests.insert_many([
        {**pr, "pr_number": 1, "author_login": "alice", "created_at": "2026-07-02T10:00:00Z", "merged_at": "2026-07-03T10:00:00Z"},
        {**pr, "pr_number": 2, "author_login": "bob", "created_at": "2026-07-02T10:00:00Z", "merged_at": "2026-07-04T10:00:00Z"},
        {**pr, "pr_number": 3, "author_login": "alice", "created_at": "2026-05-01T10:00:00Z", "merged_at": "2026-05-02T10:00:00Z"},
    ])
    return mock_db


def aggregator():
    from intelligence.developer_data_aggregator import DeveloperDataAggregator
    agg = DeveloperDataAggregator()
    agg.github_client.get_pr_reviews = AsyncMock(return_value=[
        {"id": 9, "user": {"login": "alice"}, "state": "APPROVED", "submitted_at": "2026-07-05T00:00:00Z"},
        {"id": 8, "user": {"login": "bob"}, "state": "APPROVED", "submitted_at": "2026-07-05T00:00:00Z"},
    ])
    return agg


@pytest.mark.anyio
async def test_prs_are_attributed_to_their_author_and_period_only(db):
    prs = (await aggregator()._collect_pull_requests("DEV-A", *Q3))["prs"]
    assert [pr["number"] for pr in prs] == [1]  # not Bob's PR, not last quarter's


@pytest.mark.anyio
async def test_reviews_match_the_github_login_and_never_an_empty_identity(db):
    reviews = (await aggregator()._collect_code_reviews("DEV-A", *Q3))["reviews"]
    assert {(r["pr_number"], r["reviewer"]) for r in reviews} == {(2, "alice")}  # only on Bob's PR
    assert (await aggregator()._collect_code_reviews("DEV-C", *Q3))["reviews"] == []


@pytest.mark.anyio
async def test_task_period_counts_completion_inside_the_quarter(db):
    from repositories.task_repository import TaskRepository
    await db.tasks.insert_many([
        {"id": "in", "assignee_id": "DEV-A", "status": "done", "created_at": "2026-01-01T00:00:00+00:00",
         "completed_at": "2026-08-01T00:00:00+00:00"},
        {"id": "before", "assignee_id": "DEV-A", "status": "done", "created_at": "2026-01-01T00:00:00+00:00",
         "completed_at": "2026-06-30T23:00:00+00:00"},
        {"id": "boundary", "assignee_id": "DEV-A", "status": "done", "created_at": "2026-01-01T00:00:00+00:00",
         "completed_at": "2026-10-01T00:00:00+00:00"},  # belongs to Q4 only
        {"id": "open", "assignee_id": "DEV-A", "status": "in_progress", "created_at": "2026-07-10T00:00:00+00:00"},
        {"id": "future", "assignee_id": "DEV-A", "status": "todo", "created_at": "2026-11-01T00:00:00+00:00"},
    ])
    found = await TaskRepository().find_by_assignee_and_date("DEV-A", *Q3)
    assert sorted(t["id"] for t in found) == ["in", "open"]


@pytest.mark.anyio
async def test_finishing_a_task_records_when_and_reopening_clears_it(mock_db, monkeypatch):
    from domain.services.workflow_service import WorkflowService
    service = WorkflowService()
    service.task_repo.col = mock_db.tasks
    service.transition_col = mock_db.transitions
    service.activity_repo.col = mock_db.activity
    await mock_db.tasks.insert_one({"id": "T1", "project_id": "P1", "status": "review"})
    await service.transition_task("T1", "done", "QA-1", "Quinn")
    assert (await mock_db.tasks.find_one({"id": "T1"}))["completed_at"]
    await service.transition_task("T1", "in_progress", "LEAD-1", "Lee")
    assert (await mock_db.tasks.find_one({"id": "T1"}))["completed_at"] is None


@pytest.mark.anyio
async def test_reviews_only_ask_github_about_prs_open_in_the_period(db):
    base = {"project_id": "P1", "org_id": "O1", "repo_id": "acme/shop", "author_login": "bob"}
    await db.pull_requests.insert_many([
        {**base, "pr_number": 10, "status": "open", "created_at": "2026-11-01T00:00:00Z"},  # opened after Q3
        {**base, "pr_number": 11, "status": "merged", "created_at": "2026-01-01T00:00:00Z",
         "merged_at": "2026-02-01T00:00:00Z"},  # closed before Q3
    ])
    agg = aggregator()
    await agg._collect_code_reviews("DEV-A", *Q3)
    asked = {call.args[2] for call in agg.github_client.get_pr_reviews.await_args_list}
    assert asked == {2}  # Bob's Q3 PR only (PR 1 and 3 are Alice's own)


@pytest.mark.anyio
async def test_backfill_uses_the_recorded_finish_and_leaves_unknowns(mock_db):
    from scripts import backfill_task_completed_at as backfill
    await mock_db.tasks.insert_many([
        {"id": "T1", "status": "done"}, {"id": "T2", "status": "done"},
        {"id": "T3", "status": "done", "completed_at": "2026-01-01T00:00:00+00:00"},
        {"id": "T4", "status": "todo"},
    ])
    await mock_db.transitions.insert_many([
        {"item_id": "T1", "item_type": "task", "to_status": "done", "created_at": "2026-08-01T00:00:00+00:00"},
        {"item_id": "T1", "item_type": "task", "to_status": "done", "created_at": "2026-08-05T00:00:00+00:00"},
    ])
    found, unknown = await backfill.plan(mock_db)
    assert [(t["id"], t["completed_at"]) for t in found] == [("T1", "2026-08-05T00:00:00+00:00")]
    assert [t["id"] for t in unknown] == ["T2"]
    assert await backfill.apply(mock_db, found) == 1
    assert (await mock_db.tasks.find_one({"id": "T1"}))["completed_at"] == "2026-08-05T00:00:00+00:00"
    assert await mock_db.audit_logs.count_documents({"resource_id": "T1"}) == 1
