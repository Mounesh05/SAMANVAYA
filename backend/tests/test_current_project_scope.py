"""Lists must not show work or projects whose detail page would refuse the same person."""
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from api.roles import developer, devops
from api.routes import projects
from core import authorization, database
from domain.services.project_service import ProjectService
from domain.services.qa_service import QAService
from repositories.project_repository import ProjectRepository

pytestmark = pytest.mark.anyio
DEV = {"employee_id": "D", "name": "Dev", "role": "DEVELOPER", "org_id": "O", "team_id": "T", "project_ids": ["ASSIGNED"]}


@pytest.fixture
async def db(mock_db, monkeypatch):
    monkeypatch.setattr(database, "get_db", lambda: mock_db)
    monkeypatch.setattr(authorization, "_project_repo", ProjectRepository())
    await mock_db.projects.insert_many([
        {"id": "ASSIGNED", "org_id": "O"}, {"id": "TEAM", "org_id": "O", "team_id": "T"},
        {"id": "LEFT", "org_id": "O", "team_id": "X"}, {"id": "FOREIGN", "org_id": "F", "team_id": "T"}])
    for name in ("ASSIGNED", "TEAM", "LEFT", "FOREIGN"):
        row = {"id": name, "project_id": name, "assignee_id": "D", "title": name, "status": "todo", "created_at": "2026-12-01"}
        await mock_db.tasks.insert_one(dict(row))
        await mock_db.stories.insert_one({**row, "sprint_id": "S"})
    return mock_db


async def test_developer_dashboard_drops_work_from_projects_they_left(db):
    dash = await developer.developer_dashboard(DEV)
    assert {t["id"] for t in dash["my_tasks"]} == {"ASSIGNED", "TEAM"}
    assert {s["id"] for s in dash["my_stories"]} == {"ASSIGNED", "TEAM"}
    assert (await developer.my_tasks(DEV))["total"] == 2


async def test_manager_still_finds_work_left_behind(db):
    assert await authorization.own_work_scope({**DEV, "employee_id": "L", "role": "LEAD"}, "D") == {}
    own = await authorization.own_work_scope(DEV, "D")
    assert {t["id"] for t in await db.tasks.find(own).to_list(None)} == {"ASSIGNED", "TEAM"}


async def test_pm_team_membership_never_lists_an_unmanaged_project(db):
    pm = {"employee_id": "P", "role": "PM", "org_id": "O", "team_id": "T", "project_ids": ["ASSIGNED"]}
    rows = [{"id": "ASSIGNED"}, {"id": "TEAM", "team_id": "T"}]
    with patch.object(ProjectService, "get_active_projects", AsyncMock(return_value=rows)):
        assert [p["id"] for p in await projects.list_projects("O", user=pm)] == ["ASSIGNED"]
    with pytest.raises(HTTPException) as denied:
        await QAService().accessible_project(pm, "TEAM")
    assert denied.value.status_code == 403


async def test_team_members_view_evidence_but_cannot_act_on_it(db):
    ops = {"employee_id": "OPS", "name": "Ops", "role": "DEVOPS", "org_id": "O", "team_id": "T", "project_ids": []}
    assert (await devops.devops_dashboard(ops))["linked_projects"] == 0  # nothing linked is not "zero runs"
    await db.github_project_configs.insert_one({"project_id": "TEAM", "repository_owner": "acme", "repository_name": "shop"})
    assert (await devops.devops_dashboard(ops))["linked_projects"] == 1
    for role in ("DEVOPS", "QA", "DEVELOPER"):
        person = {**ops, "role": role}
        assert await authorization.get_readable_project_ids(person) == ["TEAM"]
        assert await authorization.get_accessible_project_ids(person) == []
        await authorization.verify_code_quality_access(person, "TEAM", read=True)
        for project, read in (("TEAM", False), ("LEFT", True), ("FOREIGN", True)):
            with pytest.raises(HTTPException) as denied:
                await authorization.verify_code_quality_access(person, project, read=read)
            assert denied.value.status_code == 403
    for role in ("PM", "HR", "ADMIN"):
        assert await authorization.get_readable_project_ids({**ops, "role": role}) == []
    assert await authorization.get_readable_project_ids({**ops, "org_id": None}) == []


def test_pr_summary_names_the_failing_check():
    from integrations.github.normalizer import GitHubNormalizer
    checks = [{"name": "SonarCloud", "status": "completed", "conclusion": "failure"},
              {"name": "tests", "status": "completed", "conclusion": "success"}]
    result = GitHubNormalizer.normalize_check_runs({"check_runs": checks})
    assert result["ci_status"] == "failing" and result["failing_checks"] == ["SonarCloud"]
