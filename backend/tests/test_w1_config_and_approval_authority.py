"""Closure W1 / AL2-SAFE-05: activation and approval fail closed for every unauthorised role.

Through the real router, for each of the seven roles: starting a run, writing a
decision policy, and approving a contract or requirement source. Execution is off
by default, with no route that turns it on; only LEAD and PM may approve, never
their own proposal; HR and the CEO reach none of the engineering writes.
"""

import ast
import pathlib

import pytest

from core.config import Settings
from test_algorithm_benchmark_api import api, body, seed_run  # noqa: F401
from test_behavioral_compatibility import proposal
from test_requirement_discovery import source

pytestmark = pytest.mark.anyio

ROLES = ["DEVELOPER", "LEAD", "PM", "QA", "DEVOPS", "HR", "CEO"]
APPROVERS = {"LEAD", "PM"}
ENGINEERING = {"DEVELOPER", "LEAD", "PM", "QA", "DEVOPS"}
REVIEW = {"source_reference": "review:1", "rationale": "Reviewed scope and expected outputs", "scope_reviewed": True}


@pytest.fixture
async def routes(api, mock_db, monkeypatch):
    from core import database
    monkeypatch.setattr(database, "get_db", lambda: mock_db)
    return api


def as_user(api, role, employee="E2"):
    api.user.clear()
    api.user.update(employee_id=employee, role=role, org_id="O1", project_ids=["P1"])


def test_execution_and_ai_drafts_are_off_by_default():
    assert Settings.model_fields["ALGORITHM_BENCHMARK_ENABLED"].default is False
    assert Settings.model_fields["ALGORITHM_AI_CONTRACT_PROPOSALS_ENABLED"].default is False


def flag_writers(paths):
    """Every assignment or setattr (bare or as a method) of an ALGORITHM_* attribute."""
    writers = []
    for path in paths:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig", errors="ignore"))):
            targets = getattr(node, "targets", None) or ([node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else [])
            names = [t.attr for t in targets if isinstance(t, ast.Attribute)]
            if isinstance(node, ast.Call) and "setattr" in (getattr(node.func, "id", None), getattr(node.func, "attr", None)):
                names += [a.value for a in node.args[1:2] if isinstance(a, ast.Constant)]
            writers += [f"{path.name}:{node.lineno}" for n in names if str(n).startswith("ALGORITHM_")]
    return writers


def test_no_application_code_switches_execution_on():
    root = pathlib.Path(__file__).resolve().parents[1]
    application = [p for p in root.rglob("*.py") if not {"tests", "node_modules"} & set(p.parts) and p.name != "config.py"]
    assert len(application) > 100
    assert flag_writers(application) == []
    # Control: the same scan finds the tests' own overrides, so it is not blind.
    assert flag_writers(sorted((root / "tests").glob("test_*.py")))


@pytest.mark.parametrize("role", ROLES)
async def test_starting_a_run_fails_closed_while_execution_is_off(routes, body, role, monkeypatch):
    from api.routes import algorithms
    monkeypatch.setattr(algorithms.settings, "ALGORITHM_BENCHMARK_ENABLED", False)
    as_user(routes, role)
    response = await routes.client.post("/algorithms/runs", json=body)
    assert response.status_code == (503 if role in ENGINEERING else 403)
    routes.service.runner.run.assert_not_awaited()


@pytest.mark.parametrize("role", ROLES)
async def test_a_policy_write_needs_an_engineering_role(routes, body, role):
    run_id = await seed_run(routes, body)
    as_user(routes, role)
    response = await routes.client.post(f"/algorithms/runs/{run_id}/reevaluate",
                                        json={"decision_policy": {"id": "p", "version": "1"}})
    if role in ENGINEERING:
        assert response.status_code != 403
    else:
        assert response.status_code == 403


async def proposed(routes, path, payload):
    as_user(routes, "DEVELOPER", employee="author")
    response = await routes.client.post(path, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.parametrize("role", ROLES)
async def test_only_an_independent_lead_or_pm_approves_a_contract(routes, role):
    document = await proposed(routes, "/algorithms/contracts", proposal())
    as_user(routes, role)
    response = await routes.client.post(f"/algorithms/contracts/{document['contract_id']}/approve",
                                        json={"expected_fingerprint": document["payload_fingerprint"], **REVIEW})
    assert response.status_code == (200 if role in APPROVERS else 403), response.text
    if role in APPROVERS:
        assert response.json()["status"] == "APPROVED"
    else:
        assert "CEO" not in response.json()["detail"]  # the refusal names only roles that can approve


@pytest.mark.parametrize("role", ROLES)
async def test_only_an_independent_lead_or_pm_approves_a_requirement_source(routes, role):
    document = await proposed(routes, "/algorithms/requirements/sources", source())
    as_user(routes, role)
    response = await routes.client.post(f"/algorithms/requirements/sources/{document['source_id']}/approve",
                                        json={"expected_fingerprint": document["payload_fingerprint"], **REVIEW})
    assert response.status_code == (200 if role in APPROVERS else 403), response.text


@pytest.mark.parametrize("path,payload,approve", [
    ("/algorithms/contracts", proposal, "/algorithms/contracts/{}/approve"),
    ("/algorithms/requirements/sources", source, "/algorithms/requirements/sources/{}/approve"),
])
async def test_an_approver_cannot_approve_their_own_proposal(routes, path, payload, approve):
    as_user(routes, "LEAD", employee="lead-1")
    response = await routes.client.post(path, json=payload())
    assert response.status_code == 201, response.text
    document = response.json()
    key = document.get("contract_id") or document.get("source_id")
    response = await routes.client.post(approve.format(key),
                                        json={"expected_fingerprint": document["payload_fingerprint"], **REVIEW})
    assert response.status_code == 403
