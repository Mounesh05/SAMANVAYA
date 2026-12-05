"""Cross-organisation leak sweep: every GET route (by id and lists), called by organisation B users with organisation A's ids.

Usage (needs a local MongoDB; uses a throwaway database, never the configured one):
    python scripts/cross_org_leak_sweep.py
Exit code 1 and a list of routes when any response carries organisation A's data.
"""
import asyncio
import os
import re
import sys

os.environ["DB_NAME"] = "samanvaya_leak_sweep"  # before any app import binds a collection
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from httpx import ASGITransport, AsyncClient  # noqa: E402
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402

ORG_A_ID = "LEAKA"         # every organisation A identifier
MARKER = "LEAKMARK-ORG-A"  # appears in every organisation A document
ROLES = ("DEVELOPER", "QA", "DEVOPS", "LEAD", "PM", "HR", "CEO", "ADMIN")
ID_KEYS = ("id", "project_id", "task_id", "story_id", "sprint_id", "employee_id", "developer_id", "user_id",
           "assignee_id", "pr_id", "run_id", "defect_id", "team_id", "release_id", "incident_id", "report_id",
           "evaluation_id", "assessment_id", "approval_id", "transfer_id", "suite_id", "case_id", "execution_id",
           "contract_id", "source_id", "comment_id", "notification_id", "event_id", "repository_id", "item_id")


def org_a_document():
    doc = {key: ORG_A_ID for key in ID_KEYS}
    doc.update(org_id="ORG-A", organization_id="ORG-A", name=MARKER, title=MARKER, description=MARKER,
               email="leak@a.test", role="DEVELOPER", is_active=True, project_ids=[ORG_A_ID], status="open",
               team_lead_id=ORG_A_ID, members=[ORG_A_ID], reviewer_id=ORG_A_ID, subject_id=ORG_A_ID)
    return doc


async def seed(db, collections):
    await db.client.drop_database(db.name)
    for name in collections:
        await db[name].insert_one(org_a_document())
    await db.users.insert_many([
        {"employee_id": f"B-{role}", "name": f"B {role}", "email": f"{role.lower()}@b.test", "role": role,
         "org_id": "ORG-B", "project_ids": ["P-B"], "team_id": "T-B", "is_active": True}
        for role in ROLES])
    await db.projects.insert_one({"id": "P-B", "org_id": "ORG-B", "name": "Project B"})


def collections_in_code():
    """Every collection the backend names, e.g. col("tasks") or db["tasks"], so a fresh machine sweeps them all."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    names = set()
    for folder in ("api", "core", "domain", "repositories", "intelligence", "integrations", "services"):
        for dirpath, _, files in os.walk(os.path.join(root, folder)):
            for name in files:
                if name.endswith(".py"):
                    text = open(os.path.join(dirpath, name), encoding="utf-8", errors="ignore").read()
                    names |= set(re.findall(r"""(?:col|collection)\(\s*["']([a-z][a-z0-9_]+)["']""", text))
                    names |= set(re.findall(r"""db\[\s*["']([a-z][a-z0-9_]+)["']\s*\]""", text))
    return names


def get_routes(app):
    # The OpenAPI schema flattens included routers (app.routes keeps them nested).
    for path, operations in app.openapi()["paths"].items():
        if "get" in operations:
            yield path


async def main():
    mongo = AsyncIOMotorClient("mongodb://127.0.0.1:27017", serverSelectionTimeoutMS=3000)
    from core.config import settings
    real = collections_in_code()
    db = mongo["samanvaya_leak_sweep"]
    assert settings.DB_NAME == "samanvaya_leak_sweep", settings.DB_NAME
    await seed(db, set(real) | {"projects", "tasks", "stories", "sprints", "users", "pull_requests"})

    from main import app  # lifespan does not run under ASGITransport: no workers start
    from core.dependencies import get_current_user
    leaks, checked, errors = [], 0, 0
    actors = [{"employee_id": f"B-{r}", "role": r, "org_id": "ORG-B", "project_ids": ["P-B"], "team_id": "T-B",
               "name": r, "is_active": True} for r in ROLES]
    actors.append({**actors[0], "employee_id": "B-ADMIN", "role": "ADMIN", "is_admin": True})
    paths = sorted(set(get_routes(app)))
    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://sweep") as client:
        for actor in actors:
            app.dependency_overrides[get_current_user] = lambda actor=actor: actor
            for path in paths:
                url = re.sub(r"\{[^}]+\}", ORG_A_ID, path)
                try:
                    response = await asyncio.wait_for(client.get(url, params={"project_id": ORG_A_ID}), 20)
                except Exception:
                    errors += 1
                    continue
                checked += 1
                if response.status_code < 300 and MARKER in response.text:
                    leaks.append(f"{actor['role']}{' (admin)' if actor.get('is_admin') else ''}  GET {path}")
        # Positive control: organisation A's own CEO must see its data, or the sweep proves nothing.
        own = {"employee_id": ORG_A_ID, "role": "CEO", "org_id": "ORG-A", "project_ids": [ORG_A_ID],
               "team_id": ORG_A_ID, "name": "A", "is_active": True}
        app.dependency_overrides[get_current_user] = lambda: own
        visible = 0
        for path in paths:
            response = await client.get(re.sub(r"\{[^}]+\}", ORG_A_ID, path), params={"project_id": ORG_A_ID})
            visible += response.status_code < 300 and MARKER in response.text
    print(f"checked {checked} calls over {len(paths)} routes x {len(actors)} users; {errors} timed out/errored")
    print(f"control: organisation A's CEO sees its own data on {visible} routes")
    if visible < 10:
        print("SWEEP BROKEN: the control saw too little, so a clean result means nothing")
        return 2
    for leak in sorted(set(leaks)):
        print("LEAK", leak)
    return 1 if leaks else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
