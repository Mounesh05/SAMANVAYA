"""HR works on employees of their own organisation only, within their designation's rights."""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from api.routes import employees
from core.dependencies import get_current_user

PEOPLE = [
    {"employee_id": "HR-A", "name": "HR", "email": "hr@a.test", "role": "HR", "org_id": "ORG-A", "is_active": True},
    {"employee_id": "DEV-A", "name": "Dev A", "email": "dev@a.test", "role": "DEVELOPER", "org_id": "ORG-A", "is_active": True},
    {"employee_id": "DEV-B", "name": "Dev B", "email": "dev@b.test", "role": "DEVELOPER", "org_id": "ORG-B", "is_active": True},
]


async def _client(mock_db, monkeypatch, actor):
    monkeypatch.setattr("repositories.user_repository.col", lambda name: mock_db[name])
    monkeypatch.setattr("core.database.get_db", lambda: mock_db)
    await mock_db.users.insert_many([dict(p) for p in PEOPLE])
    app = FastAPI()
    app.include_router(employees.router)
    app.dependency_overrides[get_current_user] = lambda: actor
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.anyio
@pytest.mark.parametrize("organization, expected", [("ORG-A", {"HR-A", "DEV-A"}), (None, {"HR-A"})])
async def test_hr_lists_only_own_organisation(mock_db, monkeypatch, organization, expected):
    actor = {"employee_id": "HR-A", "role": "HR", "org_id": organization}
    async with await _client(mock_db, monkeypatch, actor) as client:
        response = await client.get("/")
    assert response.status_code == 200
    assert {p["employee_id"] for p in response.json()} == expected


@pytest.mark.anyio
async def test_hr_cannot_open_or_edit_another_organisations_employee(mock_db, monkeypatch):
    actor = {"employee_id": "HR-A", "role": "HR", "org_id": "ORG-A"}
    async with await _client(mock_db, monkeypatch, actor) as client:
        assert (await client.get("/DEV-A")).status_code == 200
        assert (await client.get("/DEV-B")).status_code == 404
        assert (await client.put("/DEV-B", json={"dept": "Sales"})).status_code == 404
    assert (await mock_db.users.find_one({"employee_id": "DEV-B"})).get("dept") is None


@pytest.mark.anyio
async def test_hr_designation_without_manage_employees_cannot_edit(mock_db, monkeypatch):
    actor = {"employee_id": "HR-A", "role": "HR", "org_id": "ORG-A", "designation": "RECRUITER"}
    async with await _client(mock_db, monkeypatch, actor) as client:
        assert (await client.put("/DEV-A", json={"dept": "Sales"})).status_code == 403


def test_employee_role_must_be_a_known_role():
    """A blank role (once set on the demo admin by an HR edit) leaves a person with no menu and no rights."""
    import pytest
    from pydantic import ValidationError
    from api.routes.employees import EmployeeCreate, EmployeeUpdate

    assert EmployeeUpdate(role="qa").role == "QA"
    assert EmployeeUpdate().role is None
    for bad in ("", "  ", "BOSS"):
        with pytest.raises(ValidationError):
            EmployeeUpdate(role=bad)
        with pytest.raises(ValidationError):
            EmployeeCreate(employee_id="E1", name="N", email="n@x.io", role=bad, dept="D")
