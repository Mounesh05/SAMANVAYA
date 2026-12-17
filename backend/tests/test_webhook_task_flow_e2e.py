"""End to end: signed GitHub deliveries through the real route, processor, workflow and repositories
(in-memory MongoDB). Only GitHub itself is replaced: repository matching and the Actions run lookup."""
import asyncio
import hashlib
import hmac
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from mongomock_motor import AsyncMongoMockClient

from core import database
from core.config import settings

pytestmark = pytest.mark.anyio
SECRET = "e2e-secret"
DEV = {"employee_id": "E5", "name": "Dev", "github_username": "dev-gh", "role": "DEVELOPER", "org_id": "ORG",
       "project_ids": ["P1"], "is_active": True}
QA = {"employee_id": "Q1", "name": "QA", "github_username": "qa-gh", "role": "QA", "org_id": "ORG",
      "project_ids": ["P1"], "is_active": True}


@pytest.fixture
async def env(monkeypatch):
    client = AsyncMongoMockClient()
    monkeypatch.setattr(database, "_client", client)
    monkeypatch.setattr(settings, "GITHUB_WEBHOOK_SECRET", SECRET)
    from api.routes import webhooks
    from domain.services import performance_service, score_refresh_queue
    from domain.services.webhook_event_processor import WebhookEventProcessor
    processor = WebhookEventProcessor()  # built after the patch, so every repository uses the test database
    processor._match_repository_to_project = AsyncMock(return_value="P1")
    processor._all_runs_passed = AsyncMock(return_value=True)
    monkeypatch.setattr(webhooks, "event_processor", processor)
    refresh = AsyncMock()
    monkeypatch.setattr(performance_service, "evaluate_for_period", refresh)
    db = client[settings.DB_NAME]
    await db.projects.insert_one({"id": "P1", "org_id": "ORG", "name": "P1"})
    await db.users.insert_many([dict(DEV), dict(QA)])
    await db.tasks.insert_many([
        {"id": "TSK-AAAAAAAA", "project_id": "P1", "assignee_id": "E5", "status": "todo", "title": "Dev task"},
        {"id": "TSK-BBBBBBBB", "project_id": "P1", "assignee_id": "Q1", "status": "review", "title": "QA task"},
    ])
    app = FastAPI()
    app.include_router(webhooks.router, prefix="/webhooks")
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async def send(event, payload, signature=None):
        body = json.dumps({"repository": {"full_name": "o/r"}, **payload}).encode()
        sig = signature or "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        response = await http.post("/webhooks/github", content=body,
                                   headers={"X-GitHub-Event": event, "X-Hub-Signature-256": sig,
                                            "Content-Type": "application/json"})
        await asyncio.gather(*tuple(getattr(processor, "_tasks", ())))
        await score_refresh_queue.process_due_jobs()
        return response

    async def status(task_id):
        return (await db.tasks.find_one({"id": task_id}))["status"]

    yield send, status, db, refresh
    await http.aclose()


async def test_developer_task_follows_push_ci_failure_and_fix(env):
    send, status, db, _ = env
    push = {"ref": "refs/heads/feature/TSK-AAAAAAAA", "commits": [{"message": "start"}],
            "pusher": {"name": "dev-gh"}, "sender": {"login": "dev-gh"}}
    assert (await send("push", push)).status_code == 200
    assert await status("TSK-AAAAAAAA") == "in_progress"

    pr = {"action": "ready_for_review", "number": 7, "pull_request": {
        "number": 7, "state": "open", "draft": False, "title": "Start", "body": "",
        "head": {"ref": "feature/TSK-AAAAAAAA"}, "user": {"login": "dev-gh"}}}
    await send("pull_request", pr)
    assert await status("TSK-AAAAAAAA") == "review"

    run = {"action": "completed", "workflow_run": {"name": "tests", "conclusion": "failure",
           "head_branch": "feature/TSK-AAAAAAAA", "head_sha": "a" * 40, "html_url": "https://ci/1"}}
    await send("workflow_run", run)
    assert await status("TSK-AAAAAAAA") == "changes_requested"
    defect = await db.qa_defects.find_one({"task_id": "TSK-AAAAAAAA"})
    assert defect["assignee_id"] == "E5" and defect["status"] == "OPEN" and "https://ci/1" in defect["description"]
    assert await db.notifications.find_one({"user_id": "E5", "type": "task_changes_requested"})

    await send("push", {**push, "commits": [{"message": "fix"}]})
    assert await status("TSK-AAAAAAAA") == "in_progress"
    assert await db.qa_defects.count_documents({}) == 1


async def test_green_ci_verifies_qa_work_and_refreshes_the_score(env):
    send, status, _, refresh = env
    run = {"action": "completed", "workflow_run": {"name": "tests", "conclusion": "success",
           "head_branch": "qa/TSK-BBBBBBBB", "head_sha": "b" * 40, "html_url": "https://ci/2"}}
    await send("workflow_run", run)
    assert await status("TSK-BBBBBBBB") == "done"
    assert refresh.await_args.args[:2] == ("ORG", "Q1") and refresh.await_args.kwargs["explain"] is False


async def test_unsigned_delivery_changes_nothing(env):
    send, status, _, _ = env
    push = {"ref": "refs/heads/feature/TSK-AAAAAAAA", "commits": [{"message": "x"}], "sender": {"login": "dev-gh"}}
    assert (await send("push", push, signature="sha256=" + "0" * 64)).status_code == 401
    assert await status("TSK-AAAAAAAA") == "todo"


@pytest.mark.parametrize("outcome,expected", [("success", True), ("pending", False), ("failure", False), (None, False)])
async def test_green_run_counts_only_when_every_run_on_the_commit_passed(outcome, expected, monkeypatch):
    from domain.services.webhook_event_processor import WebhookEventProcessor
    from integrations.github import ci_evidence
    processor = WebhookEventProcessor.__new__(WebhookEventProcessor)
    processor.github_service = type("S", (), {"api_service": type("A", (), {"client": object()})()})()
    lookup = AsyncMock(side_effect=RuntimeError("GitHub down") if outcome is None
                       else None, return_value={"reported_outcome": outcome})
    monkeypatch.setattr(ci_evidence, "collect_actions_ci", lookup)
    assert await processor._all_runs_passed({"repository": {"full_name": "o/r"}}, "a" * 40) is expected


@pytest.mark.parametrize("ai,sent_back", [
    ({"status": "completed", "risk_level": "high", "critical_issues": ["[a.py:3 S101] eval"]}, True),
    ({"status": "completed", "risk_level": "medium", "critical_issues": ["[a.py:3 S101] eval"]}, False),
    ({"status": "completed", "risk_level": "critical", "critical_issues": []}, False),
    ({"status": "failed", "risk_level": "high", "critical_issues": ["[a.py:3 S101] eval"]}, False),
])
async def test_ai_review_sends_work_back_only_for_grounded_high_risk_findings(env, monkeypatch, ai, sent_back):
    send, status, _, _ = env
    from api.routes import webhooks
    processor = webhooks.event_processor
    pr = {"number": 8, "state": "open", "draft": False, "title": "Work", "body": "",
          "head": {"ref": "feature/TSK-BBBBBBBB", "sha": "c" * 40}, "user": {"login": "qa-gh"}}
    processor.github_service.sync_pull_request = AsyncMock(return_value={
        "pr": {"id": "PR-8"}, "risk_analysis": {"risk_level": "low", "risk_score": 1}, "ai_analysis": ai})
    processor.traceability_service.link_pr_to_tasks = AsyncMock(return_value=[])
    await send("pull_request", {"action": "synchronize", "number": 8, "pull_request": pr})
    assert await status("TSK-BBBBBBBB") == ("changes_requested" if sent_back else "review")


async def test_high_review_priority_alerts_without_an_ai_review(env):
    send, _, _, _ = env
    from api.routes import webhooks
    processor = webhooks.event_processor
    pr = {"number": 8, "state": "open", "draft": False, "title": "Work", "body": "",
          "head": {"ref": "feature/other", "sha": "c" * 40}, "user": {"login": "qa-gh"}}
    processor.github_service.sync_pull_request = AsyncMock(return_value={
        "pr": {"id": "PR-8", "pr_number": 8}, "ai_analysis": None,
        "risk_analysis": {"risk_level": "HIGH", "risk_score": None, "risk_factors": ["Touches access control"]}})
    processor.traceability_service.link_pr_to_tasks = AsyncMock(return_value=[])
    processor.recommendation_engine.generate_pr_recommendations = AsyncMock(return_value=[])
    processor._get_project_team_lead = AsyncMock(return_value="lead")
    processor.notification_service.notify = AsyncMock(return_value={"id": "N-1"})
    await send("pull_request", {"action": "synchronize", "number": 8, "pull_request": pr})
    sent = processor.notification_service.notify.await_args.kwargs
    assert "#8" in sent["title"] and sent["body"] == "Review priority: high | Risk Factors: Touches access control"
