"""Closure W1 / AL2-CORE-15: an advisory retry is AI-only and never publishes for a stale source.

Both retry routes re-run only the bounded model stage over the stored evidence. They
never re-execute benchmarks, re-fetch or re-analyse source, or change a measurement or
decision. The PR route publishes nothing for a historical or superseded revision,
including one that changes while the model is running.
"""

import copy
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agents import algorithm_agent
from api.routes import algorithms
from test_algorithm_benchmark_api import api, body, seed_run  # noqa: F401

pytestmark = pytest.mark.anyio


@pytest.fixture
def model(monkeypatch):
    infer = AsyncMock(return_value={"summary": "bounded advisory"})
    monkeypatch.setattr(algorithm_agent, "infer", infer)
    return infer


# --- Benchmark run route ------------------------------------------------------------

async def test_benchmark_retry_runs_only_the_model_and_keeps_the_measurement(api, body, model):
    run_id = await seed_run(api, body)
    before = await api.service.collection.find_one({"run_id": run_id}, {"_id": 0})
    executions = api.service.runner.run.await_count
    response = await api.client.post(f"/algorithms/runs/{run_id}/advisory")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"
    model.assert_awaited_once()
    assert api.service.runner.run.await_count == executions  # no tool rerun
    after = await api.service.collection.find_one({"run_id": run_id}, {"_id": 0})
    for field in ("results", "recommendation", "decision", "request", "status"):
        assert after.get(field) == before.get(field)


async def test_benchmark_retry_of_the_same_evidence_does_not_call_the_model_again(api, body, model):
    run_id = await seed_run(api, body)
    first = await api.client.post(f"/algorithms/runs/{run_id}/advisory")
    second = await api.client.post(f"/algorithms/runs/{run_id}/advisory")
    assert first.json()["evidence_digest"] == second.json()["evidence_digest"]
    model.assert_awaited_once()


async def test_benchmark_retry_waits_for_deterministic_execution(api, body, model):
    run_id = await seed_run(api, body)
    await api.service.collection.update_one({"run_id": run_id}, {"$set": {"status": "running"}})
    response = await api.client.post(f"/algorithms/runs/{run_id}/advisory")
    assert response.status_code == 409
    model.assert_not_awaited()


async def test_benchmark_retry_of_another_organisations_run_is_not_found(api, body, model):
    run_id = await seed_run(api, body)
    api.user.update(org_id="O2")
    response = await api.client.post(f"/algorithms/runs/{run_id}/advisory")
    assert response.status_code == 404
    model.assert_not_awaited()


# --- PR analysis route --------------------------------------------------------------

PR = {"number": 7, "state": "open", "base": {"sha": "base"}, "head": {"sha": "head"}}
RECORD = {"run_id": "R1", "kind": "pr_algorithm_intelligence", "organization_id": "O1", "project_id": "P1",
          "status": "completed", "pr_id": "PR1", "pr_number": 7, "repository": "o/r",
          "base_sha": "base", "head_sha": "head", "approved_contracts": [], "approved_requirement_sources": [],
          "functions": [{"current": {"function_id": "module.py::solve"}, "static_status": "analyzed",
                         "complexity": {"time_complexity": "O(n)", "space_complexity": "O(1)"}}]}


@pytest.fixture
async def pr(api, mock_db, monkeypatch, model):
    from core import database
    import domain.services.github_api_service  # noqa: F401  (the route imports these lazily)
    import domain.services.pr_algorithm_intelligence_service  # noqa: F401
    monkeypatch.setattr(database, "get_db", lambda: mock_db)  # every col() resolves through it
    github = SimpleNamespace(client=SimpleNamespace(get_pull_request=AsyncMock(return_value=copy.deepcopy(PR))),
                             fetch_analysis_sources=AsyncMock(side_effect=AssertionError("source must not be re-fetched")))
    monkeypatch.setattr(sys.modules["domain.services.github_api_service"], "GitHubAPIService", lambda: github)
    await mock_db.code_quality_runs.insert_one(copy.deepcopy(RECORD))
    await mock_db.pull_requests.insert_one({"id": "PR1", "project_id": "P1", "status": "open", "head_sha": "head",
                                            "algorithm_intelligence_run_id": "R1"})
    return SimpleNamespace(api=api, db=mock_db, github=github, model=model)


async def stored(pr):
    return await pr.db.code_quality_runs.find_one({"run_id": "R1"}, {"_id": 0})


async def test_pr_retry_on_the_current_revision_publishes_only_an_advisory(pr):
    response = await pr.api.client.post("/algorithms/pr-intelligence/R1/advisory")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"
    pr.model.assert_awaited_once()
    pr.github.fetch_analysis_sources.assert_not_awaited()
    record = await stored(pr)
    assert record["algorithm_advisory"]["status"] == "completed"
    assert {k: record[k] for k in RECORD} == RECORD  # deterministic evidence untouched
    assert await pr.db.algorithm_benchmark_runs.count_documents({}) == 0


@pytest.mark.parametrize("change", ["new_head_in_store", "new_head_on_github", "closed_on_github", "pr_not_open"])
async def test_pr_retry_for_a_historical_revision_is_refused_before_the_model(pr, change):
    if change == "new_head_in_store":
        await pr.db.pull_requests.update_one({"id": "PR1"}, {"$set": {"head_sha": "newer"}})
    elif change == "new_head_on_github":
        pr.github.client.get_pull_request.return_value = {**PR, "head": {"sha": "newer"}}
    elif change == "closed_on_github":
        pr.github.client.get_pull_request.return_value = {**PR, "state": "closed"}
    else:
        await pr.db.pull_requests.update_one({"id": "PR1"}, {"$set": {"status": "closed"}})
    response = await pr.api.client.post("/algorithms/pr-intelligence/R1/advisory")
    assert response.status_code == 409 and "historical or superseded" in response.json()["detail"]
    pr.model.assert_not_awaited()
    assert "algorithm_advisory" not in await stored(pr)


async def test_pr_retry_after_a_new_approval_is_refused(pr):
    await pr.db.algorithm_requirement_sources.insert_one({"source_id": "S1", "project_id": "P1", "organization_id": "O1",
                                                          "status": "APPROVED", "payload_fingerprint": "f"})
    response = await pr.api.client.post("/algorithms/pr-intelligence/R1/advisory")
    assert response.status_code == 409
    pr.model.assert_not_awaited()


async def test_pr_retry_drops_an_advisory_whose_revision_changed_during_inference(pr):
    async def slow_model(facts):
        await pr.db.pull_requests.update_one({"id": "PR1"}, {"$set": {"head_sha": "newer"}})
        return {"summary": "would be stale"}
    pr.model.side_effect = slow_model
    response = await pr.api.client.post("/algorithms/pr-intelligence/R1/advisory")
    assert response.status_code == 200
    advisory = (await stored(pr))["algorithm_advisory"]
    assert advisory["status"] == "superseded" and "advisory" not in advisory


async def test_pr_retry_when_freshness_cannot_be_verified_is_unavailable(pr):
    pr.github.client.get_pull_request.side_effect = RuntimeError("GitHub unreachable")
    response = await pr.api.client.post("/algorithms/pr-intelligence/R1/advisory")
    assert response.status_code == 503
    pr.model.assert_not_awaited()


@pytest.mark.parametrize("update", [{"authority_review_required": True}, {"status": "running"}, {"functions": []}])
async def test_pr_retry_without_deterministic_evidence_is_refused(pr, update):
    await pr.db.code_quality_runs.update_one({"run_id": "R1"}, {"$set": update})
    response = await pr.api.client.post("/algorithms/pr-intelligence/R1/advisory")
    assert response.status_code == 409
    pr.model.assert_not_awaited()


async def test_pr_retry_for_another_organisation_is_not_found(pr):
    pr.api.user.update(org_id="O2")
    response = await pr.api.client.post("/algorithms/pr-intelligence/R1/advisory")
    assert response.status_code == 404
    pr.model.assert_not_awaited()
