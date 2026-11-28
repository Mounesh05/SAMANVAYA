"""Closure W1 / SEM-09, I-14: one confidence contract for every complexity record (D-W1-11).

Confidence is always present and one of high/medium/low/none; a record without a
bound is 'none'. Discovery records carry no confidence (asserted by
test_function_discovery). Python, lowered JS/TS (including the BFS shape),
historical JS records from the retired estimator, and stored report rows read
back through the API all follow it.
"""

import ast
import asyncio
import copy
import textwrap
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from api.routes import algorithms
from core.dependencies import get_current_user
from domain.services.pr_algorithm_intelligence_service import canonical_row_confidence, static_findings
from intelligence.algorithms.discovery import complexity
from intelligence.algorithms.discovery.service import discover_sources
from test_pr_algorithm_intelligence import workflow, run  # noqa: F401  (fixture)

LEVELS = set(complexity.CONFIDENCE_LEVELS)


def estimate(source):
    node = ast.parse(textwrap.dedent(source)).body[0]
    return complexity.estimate(node, node.name, facts=(), parameter_annotations={})


@pytest.mark.parametrize("source,status,confidence", [
    ("def f(xs):\n    t = 0\n    for x in xs:\n        t += x\n    return t\n", "estimated", "high"),
    # Unknown method: no bound, so no confidence (it used to say 'low').
    ("def f(xs, store):\n    for x in xs:\n        store.put(x)\n    return store\n", "unknown", "none"),
    # Space known, time unknown (a stored generator): a partial record keeps 'low'.
    ("def f(xs):\n    g = (x * x for x in xs)\n    return list(g)\n", "partial", "low"),
])
def test_python_records_follow_the_contract(source, status, confidence):
    record = estimate(source)
    assert (record["status"], record["confidence"]) == (status, confidence)


INDEX_BFS = ("function bfs(graph: Map<number, number[]>, start: number) { const seen = new Set([start]); const q = [start];"
             " let head = 0; while (head < q.length) { const v = q[head++]; for (const w of graph.get(v)!) {"
             " if (!seen.has(w)) { seen.add(w); q.push(w); } } } return seen; }")


@pytest.mark.parametrize("path,source", [
    ("m.ts", INDEX_BFS),
    ("m.js", "function f(xs) { let t = 0; for (const x of xs) { t += x; } return t; }"),
    ("m.js", "function f(xs) { return xs.map(x => x.weird()); }"),
])
def test_lowered_javascript_and_typescript_records_follow_the_contract(path, source):
    report = asyncio.run(discover_sources({path: source}, "fixture", "revision"))
    function = report.functions[0].model_dump()
    assert "confidence" not in function  # discovery carries no confidence
    record = static_findings({**function, "language": "typescript" if path.endswith(".ts") else "javascript"},
                             source)["complexity"]
    assert record["confidence"] in LEVELS
    assert record["confidence"] == complexity.canonical_confidence(record)
    if record["status"] == "unknown":
        assert record["confidence"] == "none"


@pytest.mark.parametrize("stored,expected", [
    ({"status": "estimated"}, "medium"),                       # the retired estimator's documented default
    ({"status": "estimated", "confidence": None}, "medium"),   # null was passed through before
    ({"status": "estimated", "confidence": "low"}, "low"),
    ({"status": "unknown", "confidence": "unknown"}, "none"),  # a non-canonical word
    ({"status": "unknown"}, "none"),
])
def test_historical_javascript_records_are_presented_under_the_contract(stored, expected):
    legacy = {"name": "f", "language": "javascript", "structure": {"static_cost": {
        "method": "static-ts-ast-cost-v1", "time_complexity": "O(n)" if stored["status"] == "estimated" else None,
        **stored}}}
    record = static_findings(legacy, "function f(xs) {}")["complexity"]
    assert record["legacy_estimator"] is True and record["confidence"] == expected


def test_canonical_confidence_rejects_unknown_values():
    assert complexity.canonical_confidence({"status": "estimated", "confidence": "certain"}) == "none"
    assert complexity.canonical_confidence({"status": "partial", "confidence": "medium"}) == "medium"
    assert complexity.canonical_confidence(None) == "none"


def test_a_stored_row_is_normalised_on_every_complexity_it_carries():
    row = {"complexity": {"status": "unknown", "confidence": "low"},
           "static": {"complexity": {"status": "estimated", "confidence": None, "legacy_estimator": True}},
           "static_previous": {"complexity": {"status": "estimated"}}}
    canonical_row_confidence(row)
    assert row["complexity"]["confidence"] == "none"
    assert row["static"]["complexity"]["confidence"] == "medium"
    assert row["static_previous"]["complexity"]["confidence"] == "none"


@pytest.mark.anyio
async def test_history_api_presents_older_stored_records_under_the_contract(workflow, monkeypatch):  # noqa: F811
    result = await run(workflow)
    stored = await workflow.db.code_quality_runs.find_one({"run_id": result["run_id"]})
    functions = copy.deepcopy(stored["functions"])
    # Simulate a record written before the contract: null and a non-canonical word.
    functions[0]["complexity"] = {**(functions[0].get("complexity") or {}), "status": "unknown", "confidence": "low"}
    functions[0].setdefault("static", {})["complexity"] = {"status": "estimated", "confidence": None,
                                                          "legacy_estimator": True}
    await workflow.db.code_quality_runs.update_one({"run_id": result["run_id"]}, {"$set": {"functions": functions}})
    monkeypatch.setattr(algorithms, "col", lambda name: workflow.db[name])
    monkeypatch.setattr(algorithms.ProjectRepository, "find_by_id", AsyncMock(side_effect=lambda key: {"id": key, "org_id": "org"}))
    app = FastAPI()
    app.include_router(algorithms.router)
    app.dependency_overrides[get_current_user] = lambda: {"employee_id": "dev", "role": "DEVELOPER", "org_id": "org",
                                                          "project_ids": ["P1"]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/pr-intelligence", params={"run_id": result["run_id"]})
    assert response.status_code == 200
    function = response.json()["analyses"][0]["functions"][0]
    assert function["complexity"]["confidence"] == "none"
    assert function["static"]["complexity"]["confidence"] == "medium"
    # Storage itself is not rewritten by a read.
    again = await workflow.db.code_quality_runs.find_one({"run_id": result["run_id"]})
    assert again["functions"][0]["complexity"]["confidence"] == "low"
