"""Closure W1 / AL2-CORE-05: a Mode A function with an approved contract is measured alone.

A new function with no predecessor gets standalone measured suitability on the
approved checks: one candidate, no fabricated competitor, no winner, and no
comparative claim. Without approval or with execution disabled it stays static only.
"""

import pytest

from test_pr_algorithm_intelligence import LEGACY, contract, run, workflow  # noqa: F401

pytestmark = pytest.mark.anyio

NEW = "def solve(xs):\n    return list(xs)\n"


def standalone(workflow):
    workflow.snapshots["base"] = {"module.py": LEGACY}
    workflow.snapshots["head"] = {"module.py": NEW}


async def test_an_approved_new_function_is_measured_alone_with_no_competitor_or_winner(workflow):
    standalone(workflow)
    await contract(workflow)
    result = await run(workflow)
    row = next(r for r in result["functions"] if r["current"]["qualified_name"] == "solve")
    assert row["mode"] == "A" and row["previous"] is None
    assert row["comparison_status"] == "not_applicable"
    assert row["benchmark_status"] == "completed", row.get("benchmark_reason")
    child = await workflow.benchmarks.get(row["benchmark_run_id"])
    assert child["kind"] == "pr_standalone"
    assert [c["name"] for c in child["request"]["candidates"]] == ["current"]  # nothing invented to compare against
    workflow.runner.run.assert_awaited_once()
    decision = child["decision"]
    # Production limits are unknown, so task suitability is conditional on them (the
    # task-level label is shared with comparisons); every dataset row is eligibility only.
    assert decision["unknown_requirements"]
    assert decision["task_suitability"]["status"] == "CONDITIONAL_COMPARISON"
    assert all(c["winner"] is None and c["status"] == "ELIGIBILITY_ONLY" for c in decision["dataset_comparisons"])
    assert [c["candidate"] for c in decision["candidates"]] == ["current"]


async def test_a_new_function_without_an_approved_contract_is_static_only(workflow):
    standalone(workflow)
    result = await run(workflow)
    row = next(r for r in result["functions"] if r["current"]["qualified_name"] == "solve")
    assert row["mode"] == "A" and row["static_status"] == "analyzed"
    assert row["benchmark_status"] == "blocked" and "benchmark_run_id" not in row
    workflow.runner.run.assert_not_awaited()


async def test_a_new_function_with_execution_disabled_is_static_only(workflow):
    standalone(workflow)
    await contract(workflow)
    workflow.service.enabled = False
    result = await run(workflow)
    row = next(r for r in result["functions"] if r["current"]["qualified_name"] == "solve")
    assert row["benchmark_status"] == "blocked" and "disabled" in row["benchmark_reason"]
    workflow.runner.run.assert_not_awaited()
