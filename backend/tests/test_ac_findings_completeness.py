"""DEF-AC-001 / CQ-48: bounded finding storage never silently omits findings.

The storage limit is a resource bound. When a run detects more findings than
the bound, the highest-priority findings are kept, the detected total is
recorded, and both the run and the findings page disclose the truncation.
"""
import pytest

from domain.services.quality_run_results import FINDINGS_STORAGE_LIMIT, store_findings
from intelligence.evidence.models import Finding, SeverityEnum
from tests.test_code_quality_repository_routes import BASE, repository_client  # noqa: F401 - fixture import


def _finding(index, severity):
    return Finding(id=f"FND-{index:05d}", file_path=f"src/m{index % 37:02d}.py", line_number=index % 400 + 1,
                   rule_id="RULE-1", category="maintainability", severity=severity,
                   source_tool="ruff", message=f"finding {index}")


def _oversized():
    # Low-severity findings come first in analyzer order, critical ones last:
    # a positional cut would drop exactly the findings that matter most.
    lows = [_finding(i, SeverityEnum.LOW) for i in range(FINDINGS_STORAGE_LIMIT)]
    criticals = [_finding(FINDINGS_STORAGE_LIMIT + i, SeverityEnum.CRITICAL) for i in range(7)]
    return lows + criticals


@pytest.mark.anyio
async def test_truncated_storage_keeps_highest_priority_and_reports_the_detected_total(mock_db):
    findings = _oversized()
    summary = await store_findings(mock_db.code_quality_findings, "RUN-BIG", "P", "ORG", findings)

    assert summary == {"findings_detected": len(findings), "findings_count": FINDINGS_STORAGE_LIMIT,
                       "findings_truncated": True}
    stored = await mock_db.code_quality_findings.find({"run_id": "RUN-BIG"}).to_list(None)
    assert len(stored) == FINDINGS_STORAGE_LIMIT
    assert sum(1 for f in stored if f["severity"] == "critical") == 7


@pytest.mark.anyio
async def test_storage_within_the_limit_is_complete_and_not_marked_truncated(mock_db):
    findings = [_finding(i, SeverityEnum.MEDIUM) for i in range(12)]
    summary = await store_findings(mock_db.code_quality_findings, "RUN-SMALL", "P", "ORG", findings)
    assert summary == {"findings_detected": 12, "findings_count": 12, "findings_truncated": False}


@pytest.mark.anyio
async def test_no_findings_stores_nothing_and_reports_zero(mock_db):
    summary = await store_findings(mock_db.code_quality_findings, "RUN-NONE", "P", "ORG", [])
    assert summary == {"findings_detected": 0, "findings_count": 0, "findings_truncated": False}


@pytest.mark.anyio
async def test_findings_page_discloses_truncation_and_detected_total(repository_client):
    client, _, _, db = repository_client
    await db.code_quality_runs.insert_one({
        "run_id": "RUN-BIG", "repository_id": "P", "org_id": "ORG", "status": "completed",
        "findings_detected": 507, "findings_count": FINDINGS_STORAGE_LIMIT, "findings_truncated": True})
    await store_findings(db.code_quality_findings, "RUN-BIG", "P", "ORG", _oversized())

    body = (await client.get(f"{BASE}/runs/RUN-BIG/findings", params={"limit": 7})).json()
    assert body["total"] == FINDINGS_STORAGE_LIMIT  # exact count of what can be paged
    assert body["detected_total"] == 507 and body["truncated"] is True
    assert [f["severity"] for f in body["findings"]] == ["critical"] * 7


@pytest.mark.anyio
async def test_findings_page_of_a_legacy_run_without_counts_is_not_marked_truncated(repository_client):
    client, _, _, db = repository_client
    await db.code_quality_runs.insert_one({"run_id": "RUN-OLD", "repository_id": "P", "org_id": "ORG",
                                           "status": "completed"})
    body = (await client.get(f"{BASE}/runs/RUN-OLD/findings")).json()
    assert body["truncated"] is False and body["detected_total"] is None


@pytest.mark.anyio
async def test_actionable_findings_rank_before_higher_severity_contextual_diagnostics(repository_client):
    """A contextual TS2688 (reported high) must not lead the Overview ahead of real findings."""
    from intelligence.evidence.models import Finding, SeverityEnum
    client, _, _, db = repository_client
    await db.code_quality_runs.insert_one({"run_id": "RUN-CTX", "repository_id": "P", "org_id": "ORG",
                                           "status": "completed"})
    findings = [
        Finding(id="CTX", rule_id="TSC-REPO-TS2688", source_tool="tsc-repo-wide", severity=SeverityEnum.HIGH,
                category="type", file_path="frontend/tsconfig.json", message="Cannot find type definition file"),
        Finding(id="SRC", rule_id="BANDIT-B314", source_tool="bandit", severity=SeverityEnum.MEDIUM,
                category="security", file_path="ci/upload_junit_results.py", line_number=61, message="XML parse"),
    ]
    await store_findings(db.code_quality_findings, "RUN-CTX", "P", "ORG", findings)
    body = (await client.get(f"{BASE}/runs/RUN-CTX/findings", params={"limit": 5})).json()
    assert [f["id"] for f in body["findings"]] == ["SRC", "CTX"]
    assert [f["scope"] for f in body["findings"]] == ["source", "project_context"]
    assert (body["total"], body["actionable_total"], body["contextual_total"]) == (2, 1, 1)
