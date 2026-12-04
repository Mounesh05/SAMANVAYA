"""Service/API revisions and worker instrumentation without submitted-code execution."""

import asyncio
import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from api.routes import algorithms
from benchmark_worker import python_worker
from core.dependencies import get_current_user
from domain.services.algorithm_benchmark_service import AlgorithmBenchmarkService, raw_evidence
from intelligence.algorithms.runner import DockerBenchmarkRunner
from test_deterministic_decision import fixture, constraint

pytestmark = pytest.mark.anyio


@pytest.fixture
async def context(mock_db, monkeypatch):
    request, evidence, policy = fixture()
    request["decision_policy"] = policy
    runner = DockerBenchmarkRunner()
    runner.run = AsyncMock(return_value=evidence)
    service = AlgorithmBenchmarkService(mock_db.decisions, runner)
    monkeypatch.setattr(algorithms, "service", service)
    monkeypatch.setattr(algorithms.settings, "ALGORITHM_BENCHMARK_ENABLED", True)
    monkeypatch.setattr(algorithms.ProjectRepository, "find_by_id", AsyncMock(return_value={"id": "P1", "org_id": "O1"}))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(side_effect=AssertionError("No worker execution")))
    user = {"employee_id": "E1", "role": "DEVELOPER", "org_id": "O1", "project_ids": ["P1"]}
    app = FastAPI()
    app.include_router(algorithms.router, prefix="/algorithms")
    app.dependency_overrides[get_current_user] = lambda: user
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield SimpleNamespace(request=request, evidence=evidence, policy=policy, runner=runner, service=service,
                              user=user, client=client, monkeypatch=monkeypatch)


async def complete(ctx):
    created = await ctx.service.create(ctx.request, ctx.user)
    await ctx.service.execute(created["run_id"])
    document = await ctx.service.get(created["run_id"])
    assert document["status"] == "completed", document.get("error")
    return document


async def test_policy_run_persists_initial_revision_and_server_provenance(context):
    doc = await complete(context)
    assert doc["decision"]["revision_number"] == 1
    assert doc["decision_revisions"] == [doc["decision"]]
    assert doc["decision"]["provenance"]["established_by"] == "E1"
    assert doc["decision"]["provenance"]["organization_id"] == "O1"
    assert doc["immutable_evidence_fingerprint"] == doc["decision"]["identities"]["evidence"]
    history = (await context.service.history("P1"))[0]
    assert "source" not in history["request"]["candidates"][0]
    assert history["decision"] == doc["decision"]


async def test_reevaluation_preserves_evidence_original_decision_and_legacy_recommendation(context):
    doc = await complete(context)
    before = copy.deepcopy(doc)
    context.runner.run.reset_mock()
    policy = {**context.policy, "id": "strict", "constraints": [constraint(threshold=0.1)]}
    response = await context.client.post(f"/algorithms/runs/{doc['run_id']}/reevaluate", json={"decision_policy": policy})
    assert response.status_code == 200, response.text
    revision = response.json()
    assert revision["revision_number"] == 2
    assert revision["task_suitability"]["status"] == "NO_ELIGIBLE_IMPLEMENTATION"
    after = await context.service.get(doc["run_id"])
    assert after["recommendation"] == before["recommendation"]
    assert raw_evidence(after) == raw_evidence(before)
    assert after["request"] == before["request"]
    assert after["decision_revisions"][0] == before["decision"]
    assert after["decision"] == revision
    context.runner.run.assert_not_awaited()


async def test_concurrent_revisions_are_atomic_and_ordered(context):
    doc = await complete(context)
    revisions = await asyncio.gather(*(context.service.reevaluate(doc["run_id"], {**context.policy, "id": f"p-{i}"}, context.user) for i in range(8)))
    after = await context.service.get(doc["run_id"])
    assert sorted(r["revision_number"] for r in revisions) == list(range(2, 10))
    assert len(after["decision_revisions"]) == 9
    assert len({r["revision_id"] for r in after["decision_revisions"]}) == 9
    assert after["decision"]["revision_number"] == 9
    assert raw_evidence(after) == raw_evidence(doc)


async def test_legacy_completed_run_can_receive_first_explicit_revision_without_reexecution(context):
    context.request.pop("decision_policy")
    doc = await complete(context)
    assert "decision" not in doc
    context.runner.run.reset_mock()
    revision = await context.service.reevaluate(doc["run_id"], context.policy, context.user)
    assert revision["revision_number"] == 1
    assert (await context.service.get(doc["run_id"]))["recommendation"] == doc["recommendation"]
    context.runner.run.assert_not_awaited()


async def test_tampered_preserved_evidence_rejected(context):
    doc = await complete(context)
    await context.service.collection.update_one({"run_id": doc["run_id"]}, {"$set": {"results.0.cases.0.memory_bytes": 999}})
    with pytest.raises(ValueError, match="fingerprint mismatch"):
        await context.service.reevaluate(doc["run_id"], context.policy, context.user)


async def test_changed_functional_context_rejected_without_changing_revisions(context):
    doc = await complete(context)
    await context.service.collection.update_one({"run_id": doc["run_id"]}, {"$set": {"request.datasets.0.expected": 999}})
    with pytest.raises(ValueError, match="execution context fingerprint mismatch"):
        await context.service.reevaluate(doc["run_id"], context.policy, context.user)
    after = await context.service.get(doc["run_id"])
    assert after["decision_revisions"] == doc["decision_revisions"]


@pytest.mark.parametrize("role,org,projects,status", [("HR", "O1", ["P1"], 403), ("DEVELOPER", "O2", ["P1"], 404),  # v4 BASE-04: foreign tenant reads as not found
    # 8b56018: a run in a project the caller cannot access reads as not found.
    ("DEVELOPER", "O1", [], 404), ("DEVELOPER", "O1", ["P1"], 200)])
async def test_reevaluation_uses_existing_project_authorization(context, role, org, projects, status):
    doc = await complete(context)
    context.user.update(role=role, org_id=org, project_ids=projects)
    response = await context.client.post(f"/algorithms/runs/{doc['run_id']}/reevaluate", json={"decision_policy": context.policy})
    assert response.status_code == status, response.text


@pytest.mark.parametrize("payload", [{"approved": True}, {"provenance": {"established_by": "CEO"}}, {"constraints": [constraint(approved=True)]}])
async def test_api_rejects_forged_authority_before_execution(context, payload):
    response = await context.client.post("/algorithms/runs", json={**context.request,
        "decision_policy": {**context.policy, **payload}})
    assert response.status_code == 422
    context.runner.run.assert_not_awaited()


async def test_reevaluation_rejects_pending_run_and_unknown_run(context):
    created = await context.service.create(context.request, context.user)
    for run_id, status in ((created["run_id"], 409), ("missing", 404)):
        response = await context.client.post(f"/algorithms/runs/{run_id}/reevaluate", json={"decision_policy": context.policy})
        assert response.status_code == status


async def test_new_explanation_never_selects_legacy_winner_or_model_invented_facts(context, monkeypatch):
    doc = await complete(context)
    await context.service.reevaluate(doc["run_id"], {**context.policy, "constraints": [constraint(threshold=0.1)]}, context.user)
    doc = await context.service.get(doc["run_id"])
    original_client = httpx.AsyncClient
    seen = []
    async def handler(request):
        seen.append(json.loads(request.content)["prompt"])
        return httpx.Response(200, json={"response": json.dumps({"statement_ids": ["current", "dataset-0", "constraint-0-0"]})})
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original_client(transport=httpx.MockTransport(handler)))
    answer = await context.service.explain(doc)
    assert answer["status"] == "generated"
    assert "NO_ELIGIBLE_IMPLEMENTATION" in answer["explanation"]
    assert "Recommendation: a" not in seen[0]
    async def broken(request):
        raise httpx.ConnectError("offline")
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original_client(transport=httpx.MockTransport(broken)))
    answer = await context.service.explain(doc)
    assert answer["status"] == "unavailable"
    assert "NO_ELIGIBLE_IMPLEMENTATION" in answer["explanation"]
    assert doc["decision"] == (await context.service.get(doc["run_id"]))["decision"]


async def test_worker_only_receives_server_selected_protocol_not_policy(context):
    runner = DockerBenchmarkRunner()
    async def command(*args, data=None):
        if args[0] == "run":
            payload = json.loads(data)
            assert payload["measurement_protocol"] == "independent-v2"
            assert "decision_policy" not in payload
            fresh = copy.deepcopy(context.evidence["results"][0])
            for case in fresh["cases"]:
                case["measurement_version"] = "independent-v2"  # fresh runs never report history
            result = {"environment": {}, "tools": {}, "result": fresh}
            return 0, json.dumps(result).encode(), b""
        return 0, b"", b""
    context.monkeypatch.setattr(runner, "_command", command)
    await runner._candidate(context.request, context.request["candidates"][0])


class LocalRemote:
    """Trusted fixed callback standing in for the child process; never runs submitted source."""

    def __init__(self, function, memory=12, memory_error=None, seconds=0.001):
        self.function, self.memory_value, self.memory_error, self.seconds = function, memory, memory_error, seconds

    def case(self, args, return_args):
        self.original, self.return_args = args, return_args

    def _call(self):
        args = copy.deepcopy(self.original)
        output = self.function(*args)
        no_return = output is None or output is python_worker.UNDEFINED
        keep = self.return_args == "always" or self.return_args == "if_no_return" and no_return
        return output, args if keep else None

    def run(self, loops):
        return self.seconds * loops, [self._call() for _ in range(loops)]

    def memory(self):
        output, args = self._call()
        return output, args, self.memory_value, self.memory_error


def independent(request, remote, runtime="python"):
    result = {"cases": []}
    python_worker.benchmark_independent_cases(request, remote, result, runtime)
    return result["cases"]


async def test_supervisor_reports_memory_failures_independently_of_correctness_and_timing():
    request, _, _ = fixture()
    request["measurement_protocol"] = python_worker.MEASUREMENT_VERSION
    case = independent(request, LocalRemote(lambda a, b: a + b, memory=None,
                                            memory_error="ImportError: memory instrumentation unavailable"))[0]
    assert case["correct"] is True and case["timing_status"] == "AVAILABLE"
    assert case["memory_status"] == "UNAVAILABLE" and "instrumentation" in case["memory_error"]
    assert case["measurement_version"] == "independent-v2"
    case = independent(request, LocalRemote(lambda a, b: a + b, memory=-1))[0]
    assert case["memory_status"] == "INVALID" and case["memory_bytes"] is None
    case = independent(request, LocalRemote(lambda a, b: a + b, seconds=0.0))[0]
    assert case["timing_status"] == "INVALID" and case["timing_error"] == "Zero-duration timing samples"


async def test_supervisor_validates_every_call_including_the_memory_call():
    request, _, _ = fixture()
    calls = 0

    def wrong_on_memory_call(a, b):
        nonlocal calls
        calls += 1
        return a + b if calls <= 2 + 3 * python_worker.loops_for(0.001, [a, b]) else -1
    case = independent(request, LocalRemote(wrong_on_memory_call))[0]
    assert case["correct"] is False and case["validation_status"] == "failed"
    assert "expected JSON" in case["error"] and case["timing_status"] == "AVAILABLE"
    assert case["behavioral_validation"]["status"] == "FAIL"


async def test_supervisor_marks_incomplete_timing_when_the_candidate_fails_mid_run():
    request, _, _ = fixture()
    runs = 0

    class FailingRemote(LocalRemote):
        def run(self, loops):
            nonlocal runs
            runs += 1
            if runs == 4:
                raise python_worker.CandidateError("RuntimeError: boom")
            return super().run(loops)
    case = independent(request, FailingRemote(lambda a, b: a + b))[0]
    assert case["error"] == "RuntimeError: boom" and case["correct"] is False
    assert case["timing_status"] == "INVALID" and len(case["timings_seconds"]) == 1


@pytest.mark.parametrize("runtime,output,correct", [
    ("python", None, True), ("node", python_worker.UNDEFINED, True), ("node", None, False)])
async def test_in_place_sort_semantics_per_runtime(runtime, output, correct):
    request = {"sizes": [4], "distributions": ["random"], "repetitions": 2, "seed": 1}

    def sort_in_place(values):
        values.sort()
        return output
    case = independent(request, LocalRemote(sort_in_place), runtime)[0]
    assert case["correct"] is correct


async def test_decoded_child_values_never_pass_as_portable_json():
    contract = {"correctness": "expected", "output_schema": {"type": "array"},
                "comparison": {"version": "1", "mode": "unordered_set"}}
    dataset = {"args": [], "expected": [1, 2]}
    python_worker.check_function_result(python_worker.decode(["s", [2, 1]]), [], dataset, contract)
    for tagged in (["a"], ["x"], ["u"], ["s", [1, 2]]):
        with pytest.raises(ValueError):
            python_worker.check_function_result(python_worker.decode(tagged), [], dataset,
                                                {**contract, "comparison": {"version": "1", "mode": "exact"}})
    with pytest.raises(python_worker.CandidateError):
        python_worker.decode(["forged"])


async def test_child_memory_region_excludes_cloning_and_tolerates_cleanup_failures(monkeypatch):
    tracking = False

    class Tracker:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self):
            nonlocal tracking
            tracking = True
        def __exit__(self, *args):
            nonlocal tracking
            tracking = False

    def cleanup():
        raise PermissionError("Mocked optional cleanup failure")
    monkeypatch.setitem(__import__("sys").modules, "memray", SimpleNamespace(
        Tracker=Tracker, FileReader=lambda _: SimpleNamespace(
            get_high_watermark_allocation_records=lambda: [SimpleNamespace(size=12)])))
    monkeypatch.setattr(python_worker.tempfile, "TemporaryDirectory",
                        lambda **kw: SimpleNamespace(name="unused", cleanup=cleanup))

    def call(a, b):
        assert tracking, "Only the invocation is measured"
        return a + b
    assert python_worker._measure_memory(call, [1, 2]) == (3, 12, None)
    assert not tracking
