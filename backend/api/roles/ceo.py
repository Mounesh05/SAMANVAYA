"""
CEO role-specific dashboard endpoints.
Shows: Organization health, delivery confidence, critical risks, portfolio view.
"""

from collections import Counter
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from core.organization import resolve_organization
from core.database import col
from core.dependencies import require_roles
from repositories.project_repository import ProjectRepository
from repositories.risk_repository import RiskRepository
from repositories.sprint_repository import SprintRepository
from domain.services.sprint_service import SprintService

router = APIRouter()


def _own_org(user: dict, org_id: str | None) -> str:
    """CR-011 fix: a CEO reads only their own organisation.

    Accounts without an organisation (single-organisation installs, such as the
    first-run CEO) keep the requested value.
    """
    return resolve_organization(user, org_id)


RISK_LEVELS = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
OPEN_INCIDENT = ["open", "active", "investigating"]  # "active" is a legacy status
TREND_DAYS = 30


def _day(value) -> str:
    """The YYYY-MM-DD part of a stored timestamp (ISO string or datetime)."""
    return value.date().isoformat() if isinstance(value, datetime) else str(value or "")[:10]


@router.get("/dashboard")
async def ceo_dashboard(user: dict = Depends(require_roles("CEO"))):
    """
    CEO dashboard - Organization-wide execution health.

    Returns portfolio health, delivery confidence, risk and incident mix, one
    row per active project and a daily trend of new risks and incidents.
    """
    project_repo = ProjectRepository()
    risk_repo = RiskRepository()
    sprint_repo = SprintRepository()
    scope = {"org_id": user["org_id"]} if user.get("org_id") else {"id": {"$in": []}}
    projects = await project_repo.find_all({"status": "active", **scope})
    project_ids = [project["id"] for project in projects]
    project_risks = [await risk_repo.find_open(project["id"]) for project in projects]
    all_risks = [risk for risks in project_risks for risk in risks]
    critical_risks = [risk for risk in all_risks if str(risk.get("risk_level", "")).upper() == "CRITICAL"]
    open_incidents = await col("incidents").find(
        {"status": {"$in": OPEN_INCIDENT}, "project_id": {"$in": project_ids}},
        {"_id": 0, "project_id": 1, "severity": 1},
    ).to_list(None)

    latest_quality = {}
    for run in await col("code_quality_runs").find(
        {"repository_id": {"$in": project_ids}, "quality_score": {"$ne": None}},
        {"_id": 0, "repository_id": 1, "quality_score": 1, "quality_grade": 1, "created_at": 1},
    ).sort("created_at", -1).to_list(None):
        latest_quality.setdefault(run["repository_id"], run)  # newest first, so keep the first

    completion_values = []
    rows = []
    for project, risks in zip(projects, project_risks):
        project_completion = []
        for sprint in await sprint_repo.find_by_project(project["id"]):
            # Live from the sprint's tasks: the stored figure is only final at completion.
            if sprint.get("status") == "active":
                live = await SprintService().live_completion_pct(sprint["id"])
                if live is not None:
                    project_completion.append(live)
        completion_values.extend(project_completion)
        levels = Counter(str(risk.get("risk_level", "")).upper() for risk in risks)
        rows.append({
            "project_id": project["id"],
            "name": project.get("name") or project["id"],
            "open_risks": len(risks),
            "risk_levels": {level: levels[level] for level in RISK_LEVELS},
            "open_incidents": sum(1 for incident in open_incidents if incident.get("project_id") == project["id"]),
            "delivery_pct": (
                round(sum(project_completion) / len(project_completion)) if project_completion else None
            ),
            "quality_score": latest_quality.get(project["id"], {}).get("quality_score"),
            "quality_grade": latest_quality.get(project["id"], {}).get("quality_grade"),
            "quality_at": _day(latest_quality.get(project["id"], {}).get("created_at")) or None,
        })

    today = datetime.now(timezone.utc).date()
    days = [(today - timedelta(days=offset)).isoformat() for offset in range(TREND_DAYS - 1, -1, -1)]
    since = days[0]
    trend = {day: {"date": day, "risks_opened": 0, "incidents_reported": 0} for day in days}
    for name, field in (("risks", "risks_opened"), ("incidents", "incidents_reported")):
        records = await col(name).find(
            {"project_id": {"$in": project_ids}}, {"_id": 0, "created_at": 1}
        ).to_list(None)
        for record in records:
            day = _day(record.get("created_at"))
            if day >= since and day in trend:
                trend[day][field] += 1

    level_totals = Counter(str(risk.get("risk_level", "")).upper() for risk in all_risks)
    severity_totals = Counter(str(incident.get("severity") or "medium").lower() for incident in open_incidents)

    return {
        "role": "CEO",
        "name": user["name"],
        "organization_health": {
            "total_projects": len(projects),
            "healthy_projects": sum(1 for risks in project_risks if not risks),
            "at_risk_projects": sum(1 for risks in project_risks if risks),
            "critical_projects": sum(1 for row in rows if row["risk_levels"]["CRITICAL"]),
        },
        "delivery_confidence": (
            f"{round(sum(completion_values) / len(completion_values))}%"
            if completion_values else None
        ),
        "critical_risks": len(critical_risks),
        "open_risks": len(all_risks),
        "active_incidents": len(open_incidents),
        "risk_levels": {level: level_totals[level] for level in RISK_LEVELS},
        "incident_severity": {level: severity_totals[level] for level in ("critical", "high", "medium", "low")},
        "projects": rows,
        "trend": list(trend.values()),
        "insufficient_data": not projects,
    }


@router.get("/execution-health")
async def execution_health(
    org_id: str | None = Query(None),
    user: dict = Depends(require_roles("CEO")),
):
    """
    Get organization execution health.
    
    High-level view of all projects and their health.
    """
    org_id = _own_org(user, org_id)
    project_repo = ProjectRepository()
    risk_repo = RiskRepository()
    
    projects = await project_repo.find_active(org_id)
    
    # Aggregate health across projects
    project_health = []
    for project in projects:
        risks = await risk_repo.find_open(project["id"])
        critical_risks = [r for r in risks if str(r.get("risk_level", "")).upper() == "CRITICAL"]
        
        project_health.append({
            "project_id": project["id"],
            "name": project["name"],
            "status": project["status"],
            "open_risks": len(risks),
            "critical_risks": len(critical_risks),
        })
    
    return {
        "org_id": org_id,
        "total_projects": len(projects),
        "projects": project_health,
    }


@router.get("/critical-risks")
async def critical_risks(
    org_id: str | None = Query(None),
    user: dict = Depends(require_roles("CEO")),
):
    """Get the open critical risks across the organization, with project names."""
    org_id = _own_org(user, org_id)
    project_repo = ProjectRepository()
    risk_repo = RiskRepository()

    projects = await project_repo.find_active(org_id)

    all_critical_risks = []
    for project in projects:
        for risk in await risk_repo.find_open(project["id"]):
            if str(risk.get("risk_level", "")).upper() == "CRITICAL":
                all_critical_risks.append({**risk, "project_name": project.get("name") or project["id"]})
    all_critical_risks.sort(key=lambda risk: risk.get("risk_score") or 0, reverse=True)
    
    return {
        "org_id": org_id,
        "critical_risks": all_critical_risks,
        "total": len(all_critical_risks),
    }
