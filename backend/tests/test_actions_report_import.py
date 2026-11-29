import hashlib
import io
import json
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
async def importer(mock_db, monkeypatch):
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
    return mock_db, ActionsReportImporter(client), client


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


@pytest.mark.parametrize("matching_workflow,conclusion", [(True, "success"), (True, "failure"), (False, "success")])
async def test_trusted_artifact_bytes_feed_quality_metrics(importer, monkeypatch, matching_workflow, conclusion):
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
    monkeypatch.setattr(release_discovery, "_file", AsyncMock(return_value={"content_sha256": workflow_digest}))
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
    await service.import_run("P", 4, 10, {"employee_id": "L"})
    missing = ["coverage", "pytest", "dependency-advisories-offline"]
    evidence = CodeQualityEvidence(repository_id="P", commit_sha=HEAD, primary_language="python", tools_skipped=missing)
    await attach_imported_coverage(evidence, ["app.py"], {"organization_id": "A", "project_id": "P",
                                                        "commit_sha": HEAD, "source_provenance": pinned})
    if matching_workflow and conclusion == "success":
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
