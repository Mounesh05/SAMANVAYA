"""Platform admins manage people of their own organisation only, like HR."""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from api.routes import employees, teams
from core.dependencies import get_current_user

ADMIN = {"employee_id": "ADM-A", "role": "DEVOPS", "is_admin": True, "org_id": "ORG-A"}
PEOPLE = [
    {"employee_id": "ADM-A", "name": "Admin", "email": "adm@a.test", "role": "DEVOPS", "is_admin": True, "org_id": "ORG-A", "is_active": True},
    {"employee_id": "DEV-A", "name": "Dev A", "email": "dev@a.test", "role": "DEVELOPER", "org_id": "ORG-A", "is_active": True},
    {"employee_id": "DEV-B", "name": "Dev B", "email": "dev@b.test", "role": "DEVELOPER", "org_id": "ORG-B", "is_active": True, "team_id": "T-B"},
]


async def _client(mock_db, monkeypatch, actor=ADMIN):
    monkeypatch.setattr("repositories.user_repository.col", lambda name: mock_db[name])
    monkeypatch.setattr("api.routes.teams.col", lambda name: mock_db[name])
    monkeypatch.setattr("core.database.get_db", lambda: mock_db)
    await mock_db.users.insert_many([dict(p) for p in PEOPLE])
    await mock_db.teams.insert_many([{"team_id": "T-A", "name": "Team A", "is_active": True, "org_id": "ORG-A"},
                                     {"team_id": "T-B", "name": "Team B", "is_active": True, "org_id": "ORG-B"}])
    app = FastAPI()
    app.include_router(employees.router, prefix="/employees")
    app.include_router(teams.router, prefix="/teams")
    app.dependency_overrides[get_current_user] = lambda: actor
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.anyio
async def test_admin_lists_only_own_organisation(mock_db, monkeypatch):
    async with await _client(mock_db, monkeypatch) as client:
        response = await client.get("/employees/")
    assert response.status_code == 200
    assert {p["employee_id"] for p in response.json()} == {"ADM-A", "DEV-A"}


@pytest.mark.anyio
async def test_admin_cannot_touch_another_organisations_employee(mock_db, monkeypatch):
    async with await _client(mock_db, monkeypatch) as client:
        assert (await client.get("/employees/DEV-A")).status_code == 200
        assert (await client.get("/employees/DEV-B")).status_code == 404
        assert (await client.put("/employees/DEV-B", json={"dept": "Sales"})).status_code == 404
        assert (await client.delete("/employees/DEV-B")).status_code == 404
        assert (await client.post("/employees/DEV-B/assign-team", json={"team_id": "T-A"})).status_code == 404
        assert (await client.post("/teams/T-A/members/DEV-B")).status_code == 404
        assert (await client.delete("/teams/T-B/members/DEV-B")).status_code == 404
    outsider = await mock_db.users.find_one({"employee_id": "DEV-B"})
    assert outsider.get("dept") is None and outsider["team_id"] == "T-B" and outsider["is_active"]


@pytest.mark.anyio
async def test_admin_still_manages_own_organisation(mock_db, monkeypatch):
    async with await _client(mock_db, monkeypatch) as client:
        assert (await client.post("/teams/T-A/members/DEV-A")).status_code == 200
    assert (await mock_db.users.find_one({"employee_id": "DEV-A"}))["team_id"] == "T-A"


# ── Platform Administrator role and password resets ─────────────────────────

GOOD_ORG, GOOD_EMP = "Org-Passw0rd!x9", "Emp-Passw0rd!k7"


def test_platform_administrator_role_runs_accounts_not_engineering():
    from core.permissions import Permission, get_user_permissions
    granted = get_user_permissions("ADMIN")
    assert {Permission.MANAGE_EMPLOYEES, Permission.MANAGE_TEAMS, Permission.VIEW_AUDIT_LOGS} <= granted
    assert not {Permission.VIEW_PIPELINES, Permission.TRIGGER_AI_EVALUATION, Permission.VIEW_ALL_DATA} & granted
    with_flag = get_user_permissions("ADMIN", True)
    assert Permission.MANAGE_GLOBAL_RISK_CONFIG in with_flag
    assert not {Permission.USE_ENGINEERING_INTELLIGENCE, Permission.VIEW_OWN_PERFORMANCE} & with_flag
    assert Permission.USE_ENGINEERING_INTELLIGENCE in get_user_permissions("DEVOPS", True)  # other admins keep it


@pytest.mark.anyio
async def test_only_admins_assign_the_platform_administrator_role(mock_db, monkeypatch):
    hr = {"employee_id": "HR-A", "role": "HR", "org_id": "ORG-A"}
    new = {"employee_id": "NEW-1", "name": "N", "email": "new@example.com", "role": "ADMIN", "dept": "Platform",
           "organisation_password": GOOD_ORG, "employee_password": GOOD_EMP}
    async with await _client(mock_db, monkeypatch, hr) as client:
        created = await client.post("/employees/", json=new)
        assert created.status_code == 403, created.text
        assert (await client.put("/employees/DEV-A", json={"role": "ADMIN"})).status_code == 403
    assert await mock_db.users.find_one({"employee_id": "NEW-1"}) is None


@pytest.mark.anyio
async def test_admin_resets_a_password_and_it_is_audited(mock_db, monkeypatch):
    from unittest.mock import AsyncMock
    from core.security import verify_password
    audit = AsyncMock()
    monkeypatch.setattr(employees, "log_audit", audit)
    async with await _client(mock_db, monkeypatch) as client:
        response = await client.post("/employees/DEV-A/reset-password", json={"employee_password": GOOD_EMP})
    assert response.status_code == 200
    stored = await mock_db.users.find_one({"employee_id": "DEV-A"})
    assert verify_password(GOOD_EMP, stored["employee_password"]) and stored["password_changed_at"] > 0
    assert audit.await_args.kwargs["details"] == {"fields": ["employee_password"]}
    assert GOOD_EMP not in str(audit.await_args)


@pytest.mark.anyio
@pytest.mark.parametrize("target, body, status", [
    ("DEV-B", {"employee_password": GOOD_EMP}, 404),           # another organisation
    ("ADM-A", {"employee_password": GOOD_EMP}, 400),           # yourself
    ("CEO-A", {"employee_password": GOOD_EMP}, 403),
    ("ADM-2", {"employee_password": GOOD_EMP}, 403),           # another admin
    ("DEV-A", {"employee_password": "weak"}, 422),
    ("DEV-A", {}, 422),
    ("DEV-A", {"organisation_password": GOOD_EMP, "employee_password": GOOD_EMP}, 422),
])
async def test_password_reset_is_refused(mock_db, monkeypatch, target, body, status):
    await mock_db.users.insert_many([
        {"employee_id": "CEO-A", "role": "CEO", "org_id": "ORG-A", "email": "c@a.test", "is_active": True},
        {"employee_id": "ADM-2", "role": "ADMIN", "is_admin": True, "org_id": "ORG-A", "email": "a2@a.test", "is_active": True}])
    async with await _client(mock_db, monkeypatch) as client:
        assert (await client.post(f"/employees/{target}/reset-password", json=body)).status_code == status


@pytest.mark.anyio
async def test_hr_cannot_reset_passwords(mock_db, monkeypatch):
    hr = {"employee_id": "HR-A", "role": "HR", "org_id": "ORG-A"}
    async with await _client(mock_db, monkeypatch, hr) as client:
        assert (await client.post("/employees/DEV-A/reset-password", json={"employee_password": GOOD_EMP})).status_code == 403


@pytest.mark.anyio
@pytest.mark.parametrize("changed_offset, allowed", [(-100, True), (100, False)])
async def test_sessions_issued_before_a_reset_are_signed_out(mock_db, monkeypatch, changed_offset, allowed):
    import time
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from core import dependencies
    from core.security import create_access_token
    monkeypatch.setattr("repositories.user_repository.col", lambda name: mock_db[name])
    monkeypatch.setattr(dependencies, "is_token_revoked", AsyncMock(return_value=False))
    await mock_db.users.insert_one({"employee_id": "DEV-A", "role": "DEVELOPER", "org_id": "ORG-A", "is_active": True,
                                    "password_changed_at": int(time.time()) + changed_offset})
    token = create_access_token({"sub": "DEV-A", "employee_id": "DEV-A"})
    if allowed:
        assert (await dependencies.get_current_user(f"Bearer {token}", None))["employee_id"] == "DEV-A"
    else:
        with pytest.raises(HTTPException) as error:
            await dependencies.get_current_user(f"Bearer {token}", None)
        assert error.value.status_code == 401


@pytest.mark.anyio
async def test_admin_cannot_read_or_change_another_organisations_team(mock_db, monkeypatch):
    async with await _client(mock_db, monkeypatch) as client:
        assert [t["team_id"] for t in (await client.get("/teams/")).json()] == ["T-A"]
        assert (await client.get("/teams/T-B")).status_code == 404
        assert (await client.get("/teams/T-B/members")).status_code == 404
        assert (await client.put("/teams/T-B", json={"name": "Taken"})).status_code == 404
        assert (await client.post("/teams/T-B/assign-lead", json={"employee_id": "ADM-A"})).status_code in (404, 422)
    assert (await mock_db.teams.find_one({"team_id": "T-B"}))["name"] == "Team B"
