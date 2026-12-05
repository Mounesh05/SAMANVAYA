"""Dashboard aggregates must obey the same scope as project detail endpoints."""

import pytest

from api.roles import ceo, lead, pm


@pytest.fixture
def dashboard_db(mock_db, monkeypatch):
    monkeypatch.setattr("repositories.project_repository.col", lambda name: mock_db[name])
    monkeypatch.setattr("repositories.user_repository.col", lambda name: mock_db[name])
    monkeypatch.setattr("repositories.task_repository.col", lambda name: mock_db[name])
    monkeypatch.setattr("repositories.pr_repository.col", lambda name: mock_db[name])
    monkeypatch.setattr("repositories.sprint_repository.col", lambda name: mock_db[name])
    monkeypatch.setattr("repositories.risk_repository.col", lambda name: mock_db[name])
    monkeypatch.setattr(ceo, "col", lambda name: mock_db[name])
    from repositories.project_repository import ProjectRepository
    monkeypatch.setattr("core.authorization._project_repo", ProjectRepository())
    return mock_db


@pytest.mark.anyio
async def test_ceo_dashboard_counts_only_own_tenant_projects_and_incidents(dashboard_db):
    db = dashboard_db
    await db.projects.insert_many([{"id": "P-A", "org_id": "A", "status": "active"},
                                   {"id": "P-B", "org_id": "B", "status": "active"}])
    await db.incidents.insert_many([{"project_id": "P-A", "status": "open"}, {"project_id": "P-B", "status": "open"}])
    result = await ceo.ceo_dashboard(user={"name": "CEO", "org_id": "A"})
    assert result["organization_health"]["total_projects"] == 1
    assert result["active_incidents"] == 1


@pytest.mark.anyio
async def test_ceo_dashboard_breaks_down_risks_incidents_and_trend(dashboard_db):
    from datetime import datetime, timezone
    db = dashboard_db
    today = datetime.now(timezone.utc).date().isoformat()
    await db.projects.insert_many([{"id": "P-A", "name": "Atlas", "org_id": "A", "status": "active"},
                                   {"id": "P-C", "name": "Comet", "org_id": "A", "status": "active"}])
    await db.risks.insert_many([
        {"id": "R1", "project_id": "P-A", "status": "open", "risk_level": "critical", "created_at": f"{today}T09:00:00"},
        {"id": "R2", "project_id": "P-A", "status": "open", "risk_level": "HIGH", "created_at": "2001-01-01T00:00:00"},
        {"id": "R3", "project_id": "P-A", "status": "resolved", "risk_level": "CRITICAL", "created_at": f"{today}T10:00:00"},
    ])
    await db.incidents.insert_many([
        {"project_id": "P-A", "status": "investigating", "severity": "high", "created_at": f"{today}T11:00:00"},
        {"project_id": "P-C", "status": "closed", "severity": "low", "created_at": f"{today}T11:00:00"},
    ])
    await db.code_quality_runs.insert_many([
        {"repository_id": "P-A", "quality_score": 61, "quality_grade": "C", "created_at": "2026-01-01T00:00:00"},
        {"repository_id": "P-A", "quality_score": 84, "quality_grade": "B", "created_at": "2026-02-01T00:00:00"},
    ])
    result = await ceo.ceo_dashboard(user={"name": "CEO", "org_id": "A"})

    assert result["organization_health"]["critical_projects"] == 1  # projects, not risks
    assert result["risk_levels"] == {"CRITICAL": 1, "HIGH": 1, "MEDIUM": 0, "LOW": 0}
    assert result["incident_severity"]["high"] == 1 and result["active_incidents"] == 1
    atlas = next(row for row in result["projects"] if row["project_id"] == "P-A")
    assert atlas["open_risks"] == 2 and atlas["open_incidents"] == 1 and atlas["delivery_pct"] is None
    assert (atlas["quality_score"], atlas["quality_grade"], atlas["quality_at"]) == (84, "B", "2026-02-01")
    comet = next(row for row in result["projects"] if row["project_id"] == "P-C")
    assert comet["quality_score"] is None and comet["quality_at"] is None
    assert len(result["trend"]) == 30 and result["trend"][-1] == {
        "date": today, "risks_opened": 2, "incidents_reported": 2}


@pytest.mark.anyio
async def test_pm_dashboard_and_risks_exclude_unmanaged_and_foreign_projects(dashboard_db):
    db = dashboard_db
    for identifier, org in [("P-A", "A"), ("P-OTHER", "A"), ("P-B", "B")]:
        await db.projects.insert_one({"id": identifier, "org_id": org, "status": "active"})
        await db.risks.insert_one({"id": identifier, "project_id": identifier, "status": "open", "risk_level": "HIGH"})
    actor = {"name": "PM", "org_id": "A", "project_ids": ["P-A", "P-B"]}
    result = await pm.pm_dashboard(user=actor)
    assert result["summary"]["active_projects"] == 1
    result = await pm.pm_risks(user=actor)
    assert {r["project_id"] for r in result["risks"]} == {"P-A"}


@pytest.mark.anyio
async def test_lead_dashboard_excludes_foreign_team_records_and_secret_fields(dashboard_db):
    await dashboard_db.users.insert_many([
        {"employee_id": "D-A", "name": "Developer", "role": "DEVELOPER", "is_active": True,
         "team_id": "T", "org_id": "A", "organisation_password": "hash", "employee_password": "hash",
         "future_sensitive_field": "secret"},
        {"employee_id": "D-B", "name": "Foreign", "is_active": True, "team_id": "T", "org_id": "B"},
    ])
    result = await lead.lead_dashboard(user={"employee_id": "L", "name": "Lead", "role": "LEAD", "org_id": "A", "team_id": "T"})
    assert result["summary"]["team_size"] == 1
    assert result["team_members"][0]["employee_id"] == "D-A"
    assert not {"organisation_password", "employee_password", "future_sensitive_field"}.intersection(result["team_members"][0])


@pytest.mark.anyio
async def test_lead_blockers_and_workload_only_count_team_project_tasks(dashboard_db):
    await dashboard_db.projects.insert_many([{"id": "P-T", "org_id": "A", "team_id": "T"},
                                             {"id": "P-X", "org_id": "A", "team_id": "OTHER"}])
    await dashboard_db.users.insert_one({"employee_id": "D-A", "name": "Dev", "is_active": True, "team_id": "T", "org_id": "A"})
    await dashboard_db.tasks.insert_many([{"id": "1", "assignee_id": "D-A", "project_id": "P-T", "status": "blocked"},
                                          {"id": "2", "assignee_id": "D-A", "project_id": "P-X", "status": "blocked"}])
    actor = {"employee_id": "L", "name": "Lead", "role": "LEAD", "org_id": "A", "team_id": "T"}
    result = await lead.lead_dashboard(user=actor)
    team = await lead.team_overview(user=actor)
    assert [t["id"] for t in result["blockers"]] == ["1"]
    assert team["team_members"][0]["total_tasks"] == 1
