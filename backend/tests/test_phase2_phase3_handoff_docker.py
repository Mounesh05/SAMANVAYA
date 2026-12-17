"""Group A handoff: a real Docker-executed Phase 2 run, persisted, read by the production Phase 3 reader."""

import os

import pytest

from domain.models.phase2_algorithm_evidence import validate_phase2_record
from domain.models.pr_multi_agent import PRScope
from domain.services.phase2_algorithm_reader import PersistedPhase2Reader
from domain.services.pr_multi_agent_evidence import PREvidenceResolver
from intelligence.algorithms.runner import DockerBenchmarkRunner
from test_pr_algorithm_intelligence import workflow, run, contract  # noqa: F401 - fixture

pytestmark = [pytest.mark.anyio, pytest.mark.skipif(os.environ.get("SAMANVAYA_DOCKER_BENCHMARK_TESTS") != "1",
    reason="Requires approved isolated Linux Docker worker images")]
HEAD, BASE = "a" * 40, "b" * 40


async def test_persisted_docker_phase2_run_is_pinned_into_phase3_evidence(workflow, monkeypatch):
    workflow.pr["head"]["sha"], workflow.pr["base"]["sha"] = HEAD, BASE
    workflow.snapshots.update({HEAD: workflow.snapshots.pop("head"), BASE: workflow.snapshots.pop("base")})
    await workflow.db.pull_requests.update_one({"id": "PR1"}, {"$set": {"head_sha": HEAD}})
    await contract(workflow)
    workflow.benchmarks.runner = DockerBenchmarkRunner(timeout_seconds=60)
    phase2 = await run(workflow)
    assert phase2["status"] in {"completed", "partial"}, phase2.get("status")

    scope = PRScope(owner_id="E1", organization_id="org", project_id="P1", repository="o/r", pr_number=7,
                    head_sha=HEAD, base_sha=BASE)
    reader = PersistedPhase2Reader(lambda name: workflow.db[name])
    records = [record for record in await reader.read_scoped_results(scope) if record is not None]
    assert records, "persisted Phase 2 run was not readable for the exact PR scope"
    verified = [validate_phase2_record(record, scope) for record in records]
    assert any(record.has_verified_benchmark for record in verified), [r.model_dump() for r in verified]
    child = await workflow.benchmarks.get(next(row["benchmark_run_id"] for row in phase2["functions"]
                                               if row.get("benchmark_run_id")))
    assert child["environment"]["network"] == "none"

    monkeypatch.setattr(PersistedPhase2Reader.__init__, "__defaults__", (lambda name: workflow.db[name],))
    references, observations = [], []
    assert await PREvidenceResolver(None).algorithm_observations(scope, references, observations) == []
    metrics = {row.metric: row.value for row in observations}
    assert metrics["algorithm_verified_decision"] is True
    assert [ref.kind for ref in references] == ["ALGORITHM_DECISION"] * len(references)

    # Revoking the Phase 2 contract withdraws the verified decision on the next read.
    await workflow.db.algorithm_function_contracts.update_many({}, {"$set": {"status": "REVOKED"}})
    revoked = [record for record in await reader.read_scoped_results(scope) if record is not None]
    assert revoked and not any(record.has_verified_benchmark for record in revoked)
