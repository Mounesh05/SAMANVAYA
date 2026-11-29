import pytest

from core.config import settings
from domain.services.code_quality_service import attach_imported_coverage
from intelligence.evidence.models import CodeQualityEvidence


@pytest.mark.asyncio
async def test_imported_coverage_binds_revision_scope_policy_and_digest(mock_db, monkeypatch):
    from core import database

    monkeypatch.setattr(database, "col", lambda name: mock_db[name])
    monkeypatch.setattr(settings, "RELEASE_TRUSTED_WORKFLOW_PATH", ".github/workflows/verify.yml")
    monkeypatch.setattr(settings, "RELEASE_TRUSTED_WORKFLOW_SHA256", "a" * 64)
    monkeypatch.setattr(settings, "RELEASE_TRUSTED_BUILD_REF", "main")
    context = {"project_id": "p", "organization_id": "org", "commit_sha": "1" * 40,
               "source_provenance": {"repository": "owner/repo"}}
    provenance = {"repository": "owner/repo", "commit_sha": context["commit_sha"],
                  "verification_scope": "GITHUB_ARTIFACT_BYTES_AT_RUN", "workflow_conclusion": "success",
                  "artifact_sha256": "b" * 64}
    row = {"project_id": "p", "organization_id": "org", "repository": "owner/repo", "source": "github_actions",
           "commit_sha": context["commit_sha"], "quality_coverage_files": [
               {"path": "measured.py", "covered": 2, "statements": 4},
               {"path": "unselected.py", "covered": 10, "statements": 10},
           ], "reported_coverage": {
               "artifact_provenance": provenance, "report_path": "coverage.json", "report_sha256": "c" * 64,
           }}
    evidence = CodeQualityEvidence(repository_id="p", primary_language="python",
                                   tools_skipped=["coverage", "dependency-advisories-offline"])
    result = await mock_db.test_runs.insert_one(row)
    await attach_imported_coverage(evidence, ["measured.py"], context)
    assert evidence.testing.coverage_percentage is None
    trusted = {"path": settings.RELEASE_TRUSTED_WORKFLOW_PATH, "sha256": "a" * 64, "branch": "main"}
    await mock_db.test_runs.update_one({"_id": result.inserted_id}, {"$set": {
        "reported_coverage.artifact_provenance.trusted_workflow": trusted,
    }})
    await attach_imported_coverage(evidence, ["measured.py"], {**context, "commit_sha": "2" * 40})
    await attach_imported_coverage(evidence, ["measured.py"], {**context, "organization_id": "other"})
    await attach_imported_coverage(evidence, ["measured.py", "missing.py"], context)
    assert evidence.testing.coverage_percentage is None
    await attach_imported_coverage(evidence, ["measured.py"], context)
    assert evidence.testing.coverage_percentage == 50
    assert evidence.testing.coverage_provenance["paths"] == ["measured.py"]
    assert evidence.testing.coverage_provenance["commit_sha"] == context["commit_sha"]
    assert evidence.tools_skipped == ["dependency-advisories-offline"]
