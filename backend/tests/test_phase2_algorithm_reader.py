import copy
import re

import pytest

from domain.models.phase2_algorithm_evidence import validate_phase2_record
from domain.models.pr_multi_agent import PRScope
from domain.services.phase2_algorithm_reader import PersistedPhase2Reader
from domain.services.pr_multi_agent_evidence import PREvidenceResolver

pytestmark = pytest.mark.anyio
HEAD, BASE = "a" * 40, "b" * 40


def matches(doc, query):
    for key, want in query.items():
        have = doc.get(key)
        if isinstance(want, dict) and "$in" in want:
            if have not in want["$in"]:
                return False
        elif isinstance(want, dict) and "$regex" in want:
            if not isinstance(have, str) or not re.match(want["$regex"], have, re.I):
                return False
        elif have != want:
            return False
    return True


class Collection:
    def __init__(self, docs):
        self.docs = docs

    async def find_one(self, query, projection=None, sort=None):
        return next((copy.deepcopy(d) for d in self.docs if matches(d, query)), None)


def store(**overrides):
    data = {
        "code_quality_runs": [{
            "run_id": "PRI-1", "kind": "pr_algorithm_intelligence", "organization_id": "ORG-A", "project_id": "P1",
            "repository": "Owner/Repo", "pr_id": "PR-7", "pr_number": 7, "head_sha": HEAD, "base_sha": BASE,
            "status": "completed", "completed_at": "2026-12-01T00:00:00+00:00",
            "functions": [{
                "current": {"function_id": "F1", "source_hash": "c" * 64}, "static_status": "analyzed",
                "static": {"complexity": {"status": "estimated", "time_complexity": "O(n)", "space_complexity": "O(1)",
                                          "assumptions": []}},
                "contract_id": "C1", "benchmark_run_id": "BR-1", "finding_status": "VERIFIED_WITHIN_TESTED_WORKLOADS",
            }, {"current": {"function_id": "F2"}, "static_status": "analyzed"}],
        }],
        "pull_requests": [{"id": "PR-7", "project_id": "P1", "head_sha": HEAD,
                           "algorithm_intelligence_run_id": "PRI-1", "status": "open"}],
        "algorithm_function_contracts": [{"contract_id": "C1", "project_id": "P1", "organization_id": "ORG-A",
                                          "status": "APPROVED", "payload_fingerprint": "fp-v1:" + "d" * 64,
                                          "contract": {"version": "2"}}],
        "algorithm_benchmark_runs": [{
            "run_id": "BR-1", "project_id": "P1", "status": "completed",
            "behavioral_compatibility": {"status": "COMPATIBLE_WITHIN_TESTED_CONTRACT"},
            "decision": {"engine_version": "decision-v3", "policy_id": "automatic-pr-workloads", "policy_version": "1",
                         "policy_fingerprint": "fp-v1:" + "e" * 64,
                         "candidates": [{"candidate": label, "datasets": [{"dataset_id": "D1",
                                         "timing": {"status": "AVAILABLE", "median": median}}]}
                                        for label, median in (("previous", 0.002), ("current", 0.001))],
                         "dataset_comparisons": [{"dataset_id": "D1", "status": "ELIGIBLE_WINNER", "winner": "current"}]},
        }],
    }
    for name, change in overrides.items():
        change(data[name])
    return lambda name: Collection(data[name])


def scope(**changes):
    values = {"owner_id": "E5", "organization_id": "ORG-A", "project_id": "P1", "repository": "owner/repo",
              "pr_number": 7, "head_sha": HEAD, "base_sha": BASE}
    return PRScope(**{**values, **changes})


async def test_reads_exact_persisted_result_with_verified_measurement():
    records = await PersistedPhase2Reader(store()).read_scoped_results(scope())
    first = validate_phase2_record(records[0], scope())
    assert first.provenance == "phase2_persisted" and first.report_id == "PRI-1"
    assert first.has_approved_decision and first.decision.winner == "current"
    assert first.authority.contract_hash == "d" * 64 and first.authority.policy_hash == "e" * 64
    assert (first.benchmark.baseline_value, first.benchmark.candidate_value) == (0.002, 0.001)
    assert len(records) == 1  # rows without a pinned source digest are not evidence


@pytest.mark.parametrize("override", [
    {"code_quality_runs": lambda rows: rows[0].update(organization_id="ORG-B")},
    {"code_quality_runs": lambda rows: rows[0].update(head_sha="f" * 40)},
    {"code_quality_runs": lambda rows: rows[0].update(status="failed")},
])
async def test_cross_tenant_other_revision_or_failed_runs_are_absent(override):
    assert await PersistedPhase2Reader(store(**override)).read_scoped_results(scope()) == ()


async def test_moved_pointer_is_stale_and_rejected():
    reader = PersistedPhase2Reader(store(pull_requests=lambda rows: rows[0].update(algorithm_intelligence_run_id="PRI-2")))
    record, = await reader.read_scoped_results(scope())
    with pytest.raises(ValueError, match="Stale"):
        validate_phase2_record(record, scope())


async def test_revoked_contract_withdraws_verified_decision():
    reader = PersistedPhase2Reader(store(algorithm_function_contracts=lambda rows: rows[0].update(status="REVOKED")))
    record, = await reader.read_scoped_results(scope())
    assert record.authority.state == "revoked" and not record.has_verified_benchmark
    with pytest.raises(ValueError, match="lacks current authority"):
        validate_phase2_record(record, scope())


async def test_missing_benchmark_is_blocked_not_fabricated():
    record, = await PersistedPhase2Reader(store(algorithm_benchmark_runs=lambda rows: rows.clear())).read_scoped_results(scope())
    assert (record.correctness.status, record.benchmark.status, record.decision.status) == ("blocked", "blocked", "unverified")
    assert validate_phase2_record(record, scope()).has_current_static_facts


async def test_resolver_pins_algorithm_evidence_and_activates_specialist(monkeypatch):
    from domain.services import phase2_algorithm_reader

    monkeypatch.setattr(PersistedPhase2Reader.__init__, "__defaults__", (store(),))
    references, observations = [], []
    assert await PREvidenceResolver(None).algorithm_observations(scope(), references, observations) == []
    assert [ref.kind for ref in references] == ["ALGORITHM_DECISION"]
    metrics = {row.metric: row.value for row in observations}
    assert metrics["algorithm_verified_decision"] is True and metrics["algorithm_time_bound"] == "O(n)"
    assert metrics["algorithm_candidate_median_ns"] == 1_000_000

    rejected = store(pull_requests=lambda rows: rows.clear())
    monkeypatch.setattr(PersistedPhase2Reader.__init__, "__defaults__", (rejected,))
    assert await PREvidenceResolver(None).algorithm_observations(scope(), [], []) == ["PHASE2_ALGORITHM_EVIDENCE_REJECTED"]


async def test_malformed_stored_row_is_rejected_without_crashing_evidence(monkeypatch):
    def corrupt(rows):
        rows[0]["functions"][0]["current"]["function_id"] = 123  # wrong type
        rows[0]["functions"].append("not-a-row")
    malformed = store(code_quality_runs=corrupt)
    assert await PersistedPhase2Reader(malformed).read_scoped_results(scope()) == (None,)
    monkeypatch.setattr(PersistedPhase2Reader.__init__, "__defaults__", (malformed,))
    references = []
    assert await PREvidenceResolver(None).algorithm_observations(scope(), references, []) == [
        "PHASE2_ALGORITHM_EVIDENCE_REJECTED"]
    assert references == []
