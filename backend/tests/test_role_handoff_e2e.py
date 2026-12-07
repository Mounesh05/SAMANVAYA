"""One work item through the mounted API: PM plans, Lead assigns, Developer builds, QA verifies, DevOps approves."""
import pytest
from httpx import ASGITransport, AsyncClient

from core import authorization, database
from core.ci_credentials import project_ci_token
from core.dependencies import get_current_user
from domain.services.sprint_service import SprintService
from domain.services.task_service import TaskService
from domain.services.workflow_service import WorkflowService
from repositories.project_repository import ProjectRepository
from repositories.sprint_repository import SprintRepository
from repositories.task_repository import TaskRepository

REPO, HEAD, MERGE = "pilot/service", "a" * 40, "b" * 40
PEOPLE = {
    "pm": {"role": "PM", "project_ids": ["P"]},
    "lead": {"role": "LEAD", "team_id": "T", "project_ids": []},
    "dev": {"role": "DEVELOPER", "team_id": "T", "project_ids": []},
    "qa": {"role": "QA", "team_id": "T", "project_ids": ["P"]},
    "ops": {"role": "DEVOPS", "team_id": "T", "project_ids": ["P"]},
    "team-ops": {"role": "DEVOPS", "team_id": "T", "project_ids": []},
    "outsider": {"role": "PM", "project_ids": ["OTHER"]},
}


@pytest.mark.anyio
async def test_work_moves_through_every_role_with_independent_sign_off(mock_db, monkeypatch):
    from api.routes import sprints, tasks
    from main import app

    monkeypatch.setattr(database, "get_db", lambda: mock_db)
    for module, name, value in (
        (authorization, "_project_repo", ProjectRepository()), (authorization, "_task_repo", TaskRepository()),
        (sprints, "sprint_service", SprintService()), (sprints, "sprint_repo", SprintRepository()),
        (tasks, "task_service", TaskService()), (tasks, "workflow_service", WorkflowService()),
        (tasks, "sprint_repo", SprintRepository()),
    ):
        monkeypatch.setattr(module, name, value)
    actor = {}
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: dict(actor))
    await mock_db.projects.insert_many([{"id": "P", "org_id": "O", "team_id": "T"}, {"id": "OTHER", "org_id": "O"}])
    await mock_db.users.insert_many([{"employee_id": key, "name": key, "org_id": "O", "is_active": True, **person}
                                     for key, person in PEOPLE.items()])
    await mock_db.github_project_configs.insert_one({"project_id": "P", "repository_owner": "pilot", "repository_name": "service"})
    await mock_db.qa_ci_configs.insert_one({"project_id": "P", "repository": REPO, "enabled": True})

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        async def call(who, method, path, expected, **kwargs):
            actor.clear()
            actor.update(employee_id=who, name=who, org_id="O", **PEOPLE[who])
            response = await client.request(method, "/api" + path, **kwargs)
            assert response.status_code == expected, (who, path, response.text)
            return response.json()

        plan = {"name": "S1", "project_id": "P", "goal": "Search", "start_date": "2026-12-07", "end_date": "2026-12-18"}
        await call("outsider", "POST", "/sprints/", 403, json=plan)
        sprint = await call("pm", "POST", "/sprints/", 201, json=plan)
        task = await call("lead", "POST", "/tasks/", 201, json={
            "title": "Search", "project_id": "P", "assignee_id": "dev", "sprint_id": sprint["id"]})
        url = f"/tasks/{task['id']}"

        mine = await call("dev", "GET", "/role/developer/my-tasks", 200)
        assert [row["id"] for row in mine["tasks"]] == [task["id"]]
        for status in ("in_progress", "review"):
            await call("dev", "PATCH", url + "/transition", 200, json={"status": status})
        await call("dev", "PATCH", url + "/transition", 403, json={"status": "done"})  # never your own sign-off
        await call("qa", "PATCH", url + "/transition", 200, json={"status": "done"})

        # What GitHub and CI report for the merged work.
        await mock_db.pull_requests.insert_one({"id": "pr", "pr_number": 1, "title": task["id"], "repo_id": REPO,
            "status": "merged", "head_sha": HEAD, "merge_commit_sha": MERGE, "project_id": "P"})
        await call("qa", "POST", "/qa/test-runs", 201, headers={"X-Test-Results-Token": project_ci_token("P", REPO)},
                   json={"project_id": "P", "branch": "main", "repository": REPO, "commit_sha": MERGE, "workflow_run_id": "42",
                         "run_attempt": 1, "test_suite": "acceptance", "tests_run": 1, "tests_passed": 1,
                         "tests_failed": 0, "status": "passed"})

        async def decide(who, decision, expected):
            state = await call(who, "GET", url + "/delivery", 200)
            await call(who, "POST", url + "/release-decisions", expected, json={
                "decision": decision, "revision": MERGE, "decision_version": state["decision_version"], "reason": "Reviewed"})
            return state

        await decide("ops", "approve", 409)  # QA has not verified yet
        await decide("qa", "verify_qa", 200)
        seen = await decide("team-ops", "approve", 403)  # on the team, not a member
        assert seen["needs_membership"] and not seen["can_approve"]
        await decide("ops", "approve", 200)
        final = await call("pm", "GET", url + "/delivery", 200)
        assert final["qa_verification"]["actor_id"] == "qa" and final["release_decision"]["actor_id"] == "ops"
        await decide("team-ops", "hold", 200)  # anyone on the team in DevOps can still stop a release
