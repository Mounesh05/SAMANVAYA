import hashlib
import io
import json
import os
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from core import database, authorization
from repositories.project_repository import ProjectRepository
from domain.services.actions_report_import import ActionsReportImporter
from test_actions_test_artifacts import archive

pytestmark = pytest.mark.anyio
HEAD = 'a' * 40


@pytest.fixture
async def importer(mock_db, monkeypatch, request):
    motor = None
    if getattr(request, "param", None) == "mongo":
        from uuid import uuid4
        from motor.motor_asyncio import AsyncIOMotorClient
        motor = AsyncIOMotorClient("mongodb://127.0.0.1:27017", serverSelectionTimeoutMS=2500)
        mock_db = motor["samanvaya_cq_repair_" + uuid4().hex]
        await mock_db.test_runs.create_index("id", unique=True)
    monkeypatch.setattr(database, 'get_db', lambda: mock_db)
    monkeypatch.setattr(authorization, '_project_repo', ProjectRepository())
    await mock_db.users.insert_one({'employee_id': 'L', 'role': 'LEAD', 'org_id': 'A', 'team_id': 'T', 'project_ids': ['P'], 'is_active': True})
    await mock_db.projects.insert_one({'id': 'P', 'org_id': 'A', 'team_id': 'T'})
    await mock_db.github_project_configs.insert_one({'project_id': 'P', 'repository_owner': 'owner', 'repository_name': 'repo'})
    data = archive('pytest-results.xml', '<testsuite tests="2"><testcase/><testcase/></testsuite>')
    client = SimpleNamespace(get_pull_request=AsyncMock(return_value={'number': 4, 'head': {'sha': HEAD}, 'base': {'sha': 'b' * 40, 'repo': {'full_name': 'owner/repo'}}}),
        get_workflow_run=AsyncMock(return_value={'id': 10, 'run_attempt': 1, 'head_sha': HEAD, 'status': 'completed', 'conclusion': 'success', 'head_branch': 'feature', 'repository': {'full_name': 'owner/repo'}}),
        get_workflow_artifacts=AsyncMock(return_value={'total_count': 1, 'artifacts': [{'id': 20, 'name': 'backend-test-results', 'size_in_bytes': len(data), 'expired': False, 'digest': 'sha256:' + hashlib.sha256(data).hexdigest(), 'workflow_run': {'id': 10, 'head_sha': HEAD}}]}),
        download_workflow_artifact=AsyncMock(return_value=data))
    try:
        yield mock_db, ActionsReportImporter(client), client
    finally:
        if motor:
            await motor.drop_database(mock_db.name)
            motor.close()


async def test_import_is_exact_revision_idempotent_and_eligible_as_reported_qa(importer):
    db, service, _ = importer
    first = await service.import_run('P', 4, 10, {'employee_id': 'L'})
    second = await service.import_run('P', 4, 10, {'employee_id': 'L'})
    assert first['test_run_ids'] == second['test_run_ids']
    assert await db.test_runs.count_documents({}) == 1
    row = await db.test_runs.find_one({})
    assert row['commit_sha'] == HEAD and row['tests_run'] == row['tests_passed'] == 2
    assert row['artifact_provenance']['verification_scope'] == 'GITHUB_ARTIFACT_BYTES_AT_RUN'
    assert first['coverage_status'] == 'missing'


@pytest.mark.parametrize("importer", ["memory", pytest.param(
    "mongo", marks=pytest.mark.skipif(os.getenv("SAMANVAYA_CQ_REPAIR_MONGO") != "1", reason="Opt-in disposable MongoDB"),
)], indirect=True)
async def test_pinned_mixed_coverage_and_native_audits_are_imported_and_isolated(importer, monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from api.routes.qa_test_runs import router
    from core.config import settings
    from core.dependencies import get_current_user
    from domain.services import actions_report_import
    from domain.services import release_discovery
    from domain.services.code_quality_service import attach_imported_coverage
    from domain.services.task_delivery_service import _qa
    from intelligence.analyzers.isolated import source_provenance
    from intelligence.evidence.models import CodeQualityEvidence

    db, service, client = importer
    workflow_path = ".github/workflows/ci.yml"
    digest = "d" * 64
    monkeypatch.setattr(settings, "QUALITY_TRUSTED_WORKFLOW_PATH", workflow_path)
    monkeypatch.setattr(settings, "QUALITY_TRUSTED_WORKFLOW_SHA256", "e" * 64 + "," + digest)
    monkeypatch.setattr(settings, "QUALITY_TRUSTED_BUILD_REFS", "main,feature")
    monkeypatch.setattr(settings, "QUALITY_REQUIRED_TEST_SUITES", "backend-test-results/unit.xml,frontend-test-results/vitest.xml")
    monkeypatch.setattr(release_discovery, "_file", AsyncMock(return_value={"content_sha256": digest}))
    revision = "b" * 40  # exact base, never current-head QA evidence
    repo = {"id": 41, "full_name": "owner/repo"}
    client.get_workflow_run.return_value.update(
        head_sha=revision, workflow_id=42, event="push", repository=repo, head_repository=repo,
        head_branch="main", path=workflow_path, run_started_at="2026-01-01T00:00:00Z", updated_at="2026-01-01T00:01:00Z",
    )
    sources = {
        "backend/app.py": "x = 1\n", "backend/tests/test_app.py": "assert True\n",
        "frontend/app.tsx": "export const x = 1;\n", "backend/requirements.txt": "example==1.2.3\n",
        "frontend/vite.config.ts": "export default {};\n",
        "frontend/package.json": '{"dependencies":{"example":"1.2.3"}}',
        "frontend/package-lock.json": '{"packages":{"node_modules/example":{"version":"1.2.3"}}}',
    }
    pinned = source_provenance("P", "owner/repo", revision, sources, "A")
    counts = {"covered_lines": 78, "num_statements": 87}
    lines = {"lines": {"covered": 29, "total": 205}}
    artifacts, raw = [], []

    def item(ident, name, xml, reports):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as entries:
            entries.writestr(xml, f'<testsuite name="{xml}"><testcase/></testsuite>')
            for path, value in reports.items():
                entries.writestr(path, json.dumps(value))
        data = buffer.getvalue()
        raw.append(data)
        artifacts.append({"id": ident, "name": name, "size_in_bytes": len(data), "expired": False,
                          "digest": "sha256:" + hashlib.sha256(data).hexdigest(), "created_at": "2026-01-01T00:00:30Z",
                          "workflow_run": {"id": 10, "head_sha": revision, "repository_id": 41,
                                           "head_repository_id": 41, "head_branch": "main"}})

    def inputs(*paths):
        return {path: pinned["source_hashes"][path] for path in paths}

    item(20, "backend-test-results", "unit.xml", {
        "coverage.json": {"totals": counts, "files": {"backend/app.py": {"summary": counts}}},
        "quality-evidence.json": {"audit": {"tool": "pip-audit", "inputs": inputs("backend/requirements.txt")}},
        "pip-audit.json": {"dependencies": [{"name": "example", "version": "1.2.3", "vulns": []}]},
    })
    item(21, "frontend-test-results-10-1", "vitest.xml", {
        "coverage-summary.json": {"total": lines, "frontend/app.tsx": lines},
        "quality-evidence.json": {"audit": {"tool": "npm-audit", "inputs": inputs(
            "frontend/package.json", "frontend/package-lock.json")}},
        "npm-audit.json": {"auditReportVersion": 2, "vulnerabilities": {"example": {
            "name": "example", "severity": "moderate", "isDirect": True, "nodes": ["node_modules/example"],
            "via": [{"source": 1}]}},
            "metadata": {"vulnerabilities": {"critical": 0, "high": 0, "moderate": 1, "low": 0, "info": 0, "total": 1}}},
    })
    client.get_workflow_artifacts.return_value = {"total_count": len(artifacts), "artifacts": artifacts}
    client.download_workflow_artifact.side_effect = lambda owner, name, ident: raw[ident - 20]
    app = FastAPI()
    app.include_router(router, prefix="/api/qa")
    app.dependency_overrides[get_current_user] = lambda: {"employee_id": "L", "role": "LEAD"}
    monkeypatch.setattr(actions_report_import, "GitHubClient", lambda: client)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
        for _ in range(2):
            response = await api.post("/api/qa/projects/P/import-actions-results",
                                      json={"pr_number": 4, "workflow_run_id": 10})
            assert response.status_code == 200
            receipt = response.json()
    assert receipt["revision_kind"] == "pr_base"
    assert receipt["reported_coverage"]["coverage_percentage"] == pytest.approx(100 * 107 / 292)
    assert await db.test_runs.count_documents({}) == 2
    assert await db.qa_ci_configs.count_documents({}) == 0
    await db.qa_ci_configs.insert_one({"project_id": "P", "org_id": "A", "repository": "owner/repo", "enabled": True})
    assert (await _qa({"project_id": "P"}, "owner/repo", revision, 4))["status"] == "unknown"
    evidence = CodeQualityEvidence(repository_id="P", primary_language="python",
                                   tools_skipped=["coverage", "pytest", "dependency-advisories-offline"])
    context = {"organization_id": "A", "project_id": "P", "commit_sha": revision,
               "source_files": sources, "source_provenance": pinned, "coverage_scope": "repository"}
    await attach_imported_coverage(evidence, list(sources), context)
    assert evidence.testing.total_tests == 2
    assert evidence.testing.coverage_percentage == pytest.approx(100 * 107 / 292)
    assert evidence.testing.coverage_provenance["scope"] == "repository"
    assert {item["measurement_unit"] for item in evidence.testing.coverage_provenance["components"]} == {
        "executable_statements", "executable_lines",
    }
    assert len(evidence.security.dependency_advisory_provenance["reports"]) == 2
    finding, = evidence.security.dependency_vulnerabilities
    assert finding["severity"] == "medium" and finding["advisory_ids"] == ["1"]
    assert finding["installations"] == [{"path": "node_modules/example", "version": "1.2.3"}]
    from intelligence.quality_engine import QualityEngine
    from intelligence.risk_engine import RiskEngine
    assert QualityEngine()._static_security_penalty(evidence) == 2
    risk = await RiskEngine().analyze_evidence(evidence)
    assert risk["dimension_scores"]["dependency_vulnerabilities"] == 20

    # Removing the frontend's own coverage cannot cause Python coverage to attach to it.
    item(22, "frontend-test-results-10-1", "vitest.xml", {})
    client.get_workflow_artifacts.return_value = {"total_count": 2, "artifacts": [artifacts[0], artifacts[2]]}
    receipt = await service.import_run("P", 4, 10, {"employee_id": "L"})
    frontend = await db.test_runs.find_one({"id": receipt["test_run_ids"][1]})
    assert frontend["coverage_status"] == "missing" and not frontend.get("reported_coverage")
    assert await db.test_runs.count_documents({"quality_import_active": False}) == 1
    partial = CodeQualityEvidence(repository_id="P", primary_language="python", tools_skipped=["coverage"])
    await attach_imported_coverage(partial, list(sources), context)
    assert partial.testing.coverage_status == "partial" and partial.testing.coverage_percentage is None


@pytest.mark.parametrize("matching_workflow,conclusion,digest_matches", [
    (True, "success", True), (True, "failure", True), (False, "success", True), (True, "success", False),
])
async def test_trusted_artifact_bytes_feed_quality_metrics(importer, monkeypatch, matching_workflow, conclusion,
                                                          digest_matches):
    from core.config import settings
    from domain.services import release_discovery
    from domain.services.code_quality_service import attach_imported_coverage
    from intelligence.analyzers.isolated import source_provenance
    from intelligence.evidence.models import CodeQualityEvidence

    _, service, client = importer
    sources = {"app.py": "x = 1\n", "requirements.txt": "packaging==24.2\n"}
    pinned = source_provenance("P", "owner/repo", HEAD, sources, "A")
    workflow_path = ".github/workflows/samanvaya-qa.yml"
    workflow_digest = "f" * 64
    monkeypatch.setattr(settings, "RELEASE_TRUSTED_WORKFLOW_PATH", workflow_path)
    monkeypatch.setattr(settings, "RELEASE_TRUSTED_WORKFLOW_SHA256", workflow_digest)
    monkeypatch.setattr(settings, "RELEASE_TRUSTED_BUILD_REF", "main")
    monkeypatch.setattr(settings, "RELEASE_REQUIRED_TEST_SUITES", "test-results/unit.xml")
    monkeypatch.setattr(release_discovery, "_file", AsyncMock(
        return_value={"content_sha256": workflow_digest if digest_matches else "e" * 64},
    ))
    repo = {"id": 41, "full_name": "owner/repo"}
    run = client.get_workflow_run.return_value
    run.update(workflow_id=42, event="push", repository=repo, head_repository=repo, head_branch="main",
               conclusion=conclusion,
               path=workflow_path if matching_workflow else ".github/workflows/untrusted.yml",
               run_started_at="2026-01-01T00:00:00Z", updated_at="2026-01-01T00:01:00Z")
    measured = {"covered_lines": 1, "num_statements": 1}
    report = {"schema": "samanvaya-dependency-advisories-v1", "complete": True,
              "manifests": {"requirements.txt": pinned["source_hashes"]["requirements.txt"]}, "findings": []}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as files:
        case = "<testcase><failure/></testcase>" if conclusion == "failure" else "<testcase/>"
        files.writestr("unit.xml", f'<testsuite tests="1">{case}</testsuite>')
        files.writestr("coverage.json", json.dumps({"totals": measured, "files": {"app.py": {"summary": measured}}}))
        files.writestr("dependency-advisories.json", json.dumps(report))
    data = buffer.getvalue()
    artifact = client.get_workflow_artifacts.return_value["artifacts"][0]
    artifact.update(name="test-results-10-1", size_in_bytes=len(data), digest="sha256:" + hashlib.sha256(data).hexdigest(),
                    created_at="2026-01-01T00:00:30Z")
    artifact["workflow_run"].update(repository_id=41, head_repository_id=41, head_branch="main")
    client.download_workflow_artifact.return_value = data
    receipt = await service.import_run("P", 4, 10, {"employee_id": "L"})
    missing = ["coverage", "pytest", "dependency-advisories-offline"]
    evidence = CodeQualityEvidence(repository_id="P", commit_sha=HEAD, primary_language="python", tools_skipped=missing)
    await attach_imported_coverage(evidence, ["app.py"], {"organization_id": "A", "project_id": "P",
                                                        "commit_sha": HEAD, "source_provenance": pinned})
    if not digest_matches:
        assert receipt["coverage_trust_statuses"] == ["workflow_digest_mismatch"]
        assert evidence.testing.coverage_unavailable_reason == "workflow_digest_mismatch"
        assert evidence.testing.coverage_percentage is None
    elif matching_workflow and conclusion == "success":
        assert evidence.tools_skipped == []
        assert evidence.testing.passed_tests == 1 and evidence.testing.coverage_percentage == 100
        assert evidence.security.dependency_advisory_provenance["repository_id"] == 41
    elif matching_workflow:
        assert evidence.testing.failed_tests == 1 and evidence.testing.test_count_provenance
        assert evidence.testing.coverage_percentage is None
        assert "dependency-advisories-offline" in evidence.tools_skipped
    else:
        assert evidence.tools_skipped == missing
        assert evidence.testing.coverage_percentage is None


@pytest.mark.parametrize('case', ['foreign_org', 'inactive', 'revoked_permission', 'stale_revision', 'wrong_repository', 'digest', 'expired', 'attempt_changed'])
async def test_scope_integrity_or_permission_failure_never_imports(importer, case):
    db, service, client = importer
    if case == 'foreign_org':
        await db.projects.update_one({'id': 'P'}, {'$set': {'org_id': 'B'}})
    elif case == 'inactive':
        await db.users.update_one({'employee_id': 'L'}, {'$set': {'is_active': False}})
    elif case == 'revoked_permission':
        await db.users.update_one({'employee_id': 'L'}, {'$set': {'role': 'DEVELOPER'}})
    elif case == 'stale_revision':
        client.get_workflow_run.return_value['head_sha'] = 'c' * 40
    elif case == 'wrong_repository':
        client.get_workflow_run.return_value['repository']['full_name'] = 'foreign/repo'
    elif case == 'digest':
        client.get_workflow_artifacts.return_value['artifacts'][0]['digest'] = 'sha256:' + '0' * 64
    elif case == 'expired':
        client.get_workflow_artifacts.return_value['artifacts'][0]['expired'] = True
    else:
        first = dict(client.get_workflow_run.return_value)
        client.get_workflow_run.side_effect = [first, {**first, 'run_attempt': 2}]
    with pytest.raises(HTTPException):
        await service.import_run('P', 4, 10, {'employee_id': 'L'})
    assert await db.test_runs.count_documents({}) == 0


async def test_import_of_actual_merge_commit_and_legacy_provenance_refresh(importer):
    db, service, client = importer
    merge = 'c' * 40
    pr = client.get_pull_request.return_value
    pr.update(merge_commit_sha=merge, state='open', merged=False)
    client.get_workflow_run.return_value['head_sha'] = merge
    client.get_workflow_artifacts.return_value['artifacts'][0]['workflow_run']['head_sha'] = merge
    with pytest.raises(HTTPException):
        await service.import_run('P', 4, 10, {'employee_id': 'L'})
    pr.update(state='closed', merged=True)
    receipt = await service.import_run('P', 4, 10, {'employee_id': 'L'})
    query = {'id': receipt['test_run_ids'][0]}
    row = await db.test_runs.find_one(query)
    assert row['commit_sha'] == merge
    assert row['artifact_provenance']['revision_kind'] == 'merge_commit'
    await db.test_runs.update_one(query, {'$unset': {'artifact_provenance.workflow_conclusion': ''}})
    await service.import_run('P', 4, 10, {'employee_id': 'L'})
    refreshed = await db.test_runs.find_one(query)
    assert refreshed['received_at'] == row['received_at']
    assert refreshed['artifact_provenance']['workflow_conclusion'] == 'success'


@pytest.mark.parametrize("versions,complete", [
    ({"example-lib": "1.2.3"}, True), ({"example-lib": "1.2.2"}, False), ({}, False), (None, False),
])
def test_pip_audit_checks_the_pinned_manifest_inventory(versions, complete):
    from domain.services.code_quality_service import _pip_audit_covers_inputs

    path = "nested/requirements.txt"
    assert _pip_audit_covers_inputs(
        {"manifests": {path: "digest"}, "audited_versions": versions},
        {path: "# pinned\nExample_Lib==1.2.3  # comment\n"},
    ) is complete


@pytest.mark.skipif(os.getenv("SAMANVAYA_TASKFLOW_LIVE_CI") != "1", reason="Opt-in read-only TaskFlow and disposable MongoDB")
@pytest.mark.parametrize("number,run_id,expected_sha,artifact_id", [
    (4, 44521183772, "8ad02ac50587c6bb668dc480ae68efdc9f411b68", 14527743600),
    (5, 46217315565, "373f2f06069f9f81410e9ffec27e432800e67088", 15291947616),
])
async def test_live_taskflow_ci_import_to_disposable_mongo(monkeypatch, number, run_id, expected_sha, artifact_id):
    from uuid import uuid4
    import httpx
    from core.config import settings
    from core.dependencies import get_current_user
    from main import app
    from motor.motor_asyncio import AsyncIOMotorClient

    token = os.environ.get("SAMANVAYA_TASKFLOW_READ_TOKEN")
    assert bool(token), "The existing authorized GitHub integration is required"
    motor = AsyncIOMotorClient("mongodb://127.0.0.1:27017", serverSelectionTimeoutMS=5000)
    name = "samanvaya_taskflow_ci_test_" + uuid4().hex
    db = motor[name]
    monkeypatch.setattr(database, "get_db", lambda: db)
    monkeypatch.setattr(authorization, "_project_repo", ProjectRepository())
    monkeypatch.setattr(settings, "GITHUB_TOKEN", token)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: {"employee_id": "LEAD-LAB", "role": "LEAD"})
    try:
        await motor.admin.command("ping")
        await db.users.insert_one({"employee_id": "LEAD-LAB", "role": "LEAD", "org_id": "LAB",
                                   "team_id": "T", "project_ids": ["PILOT"], "is_active": True})
        await db.projects.insert_one({"id": "PILOT", "org_id": "LAB", "team_id": "T"})
        await db.github_project_configs.insert_one({"project_id": "PILOT", "repository_owner": "Mounesh05",
                                                    "repository_name": "taskflow-samanvaya-lab"})
        path = "/api/qa/projects/PILOT/import-actions-results"
        request = {"pr_number": number, "workflow_run_id": run_id}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            first = await client.post(path, json=request)
            assert first.status_code == 200
            result = first.json()
            assert result["commit_sha"] == expected_sha and result["repository"] == "Mounesh05/taskflow-samanvaya-lab"
            repeat = await client.post(path, json=request)
            assert repeat.status_code == 200 and result["test_run_ids"] == repeat.json()["test_run_ids"]
            await db.users.update_one({"employee_id": "LEAD-LAB"}, {"$set": {"org_id": "FOREIGN"}})
            assert (await client.post(path, json=request)).status_code == 403
        rows = await db.test_runs.find({"project_id": "PILOT", "organization_id": "LAB", "commit_sha": expected_sha},
                                      {"_id": 0}).to_list(8)
        assert len(rows) == len(result["test_run_ids"]) == 1
        row = rows[0]
        assert row["artifact_provenance"]["artifact_id"] == artifact_id and row["tests_run"] > 0
        assert row["coverage_percentage"] == (row.get("reported_coverage") or {}).get("coverage_percentage")
        print(json.dumps({"pr": number, "run_id": run_id, "attempt": row["run_attempt"], "revision": expected_sha,
                          "artifact_id": artifact_id, "artifact_sha256": row["artifact_provenance"]["artifact_sha256"],
                          "tests_run": row["tests_run"], "passed": row["tests_passed"], "failed": row["tests_failed"],
                          "skipped": row["tests_skipped"], "coverage_status": result["coverage_status"],
                          "duplicate_idempotent": True, "foreign_tenant_denied": True}, sort_keys=True))
    finally:
        await motor.drop_database(name)
        motor.close()
