import json
from pathlib import Path

import pytest

from domain.models.phase2_algorithm_evidence import (
    Phase2AlgorithmEvidenceV1, Phase2AlgorithmEvidenceReader, validate_phase2_record,
)
from domain.models.pr_multi_agent import PRScope

pytestmark = pytest.mark.anyio


def scope(**changes):
    values = {"owner_id": "E5", "organization_id": "ORG-A", "project_id": "P1",
        "repository": "owner/repo", "pr_number": 7, "head_sha": "a" * 40, "base_sha": "b" * 40}
    return PRScope(**{**values, **changes})


def fixture_data():
    path = Path(__file__).parent / "fixtures" / "phase2_algorithm_evidence_v1.json"
    return json.loads(path.read_text(encoding="utf-8"))


class FixtureReader:
    def __init__(self, value):
        self.value = value

    async def read_scoped_results(self, _scope):
        return (Phase2AlgorithmEvidenceV1.model_validate(self.value),) if self.value is not None else ()


async def test_versioned_reader_accepts_complete_synthetic_record_without_live_promotion():
    reader: Phase2AlgorithmEvidenceReader = FixtureReader(fixture_data())
    record, = await reader.read_scoped_results(scope())
    assert validate_phase2_record(record, scope(), allow_synthetic=True).has_current_static_facts
    assert record.has_verified_benchmark and record.has_approved_decision
    with pytest.raises(ValueError, match="Synthetic"):
        validate_phase2_record(record, scope())


async def test_static_only_and_missing_phase2_results_do_not_promote_decisions():
    data = fixture_data()
    data["authority"] = {"state": "missing"}
    data["correctness"] = {"status": "not_run"}
    data["benchmark"] = {"status": "blocked"}
    data["decision"] = {"status": "unverified"}
    static_only = (await FixtureReader(data).read_scoped_results(scope()))[0]
    assert validate_phase2_record(static_only, scope(), allow_synthetic=True).has_current_static_facts
    assert not static_only.has_verified_benchmark and not static_only.has_approved_decision
    assert await FixtureReader(None).read_scoped_results(scope()) == ()


async def test_revoked_authority_invalidates_benchmark_and_decision():
    data = fixture_data()
    data["authority"]["state"] = "revoked"
    data["decision"] = {"status": "unverified"}
    record = (await FixtureReader(data).read_scoped_results(scope()))[0]
    assert validate_phase2_record(record, scope(), allow_synthetic=True).has_current_static_facts
    assert not record.has_verified_benchmark and not record.has_approved_decision


@pytest.mark.parametrize("changes, expected_scope", [
    ({"current": False}, scope()),
    ({"revision": "b" * 40}, scope()),
    ({}, scope(organization_id="ORG-B")),
])
async def test_stale_revision_and_cross_tenant_records_are_rejected(changes, expected_scope):
    data = {**fixture_data(), **changes}
    record = (await FixtureReader(data).read_scoped_results(scope()))[0]
    with pytest.raises(ValueError):
        validate_phase2_record(record, expected_scope, allow_synthetic=True)


@pytest.mark.parametrize("mutation", [
    lambda data: data["benchmark"].update(candidate_unit="ops/s"),
    lambda data: data["benchmark"].update(candidate_value=None),
    lambda data: data.update(unexpected_field="not accepted"),
])
async def test_incomparable_incomplete_or_unrecognized_evidence_is_rejected(mutation):
    data = fixture_data()
    mutation(data)
    with pytest.raises(ValueError):
        (await FixtureReader(data).read_scoped_results(scope()))[0]
