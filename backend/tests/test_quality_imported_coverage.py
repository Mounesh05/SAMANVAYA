import hashlib
import os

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
                  "artifact_sha256": "b" * 64, "repository_id": 11, "workflow_run_id": 22, "run_attempt": 1}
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


@pytest.mark.asyncio
@pytest.mark.parametrize("newer_attempt,worker_image", [ (False, None), (True, None), pytest.param(
    False, os.getenv("SAMANVAYA_CQ_EVIDENCE_IMAGE"),
    marks=pytest.mark.skipif(not os.getenv("SAMANVAYA_CQ_EVIDENCE_IMAGE"), reason="Opt-in isolated quality worker"),
    id="real-isolated-worker",
)])
async def test_complete_and_partial_imported_measurements(mock_db, monkeypatch, newer_attempt, worker_image):
    from core import database
    from domain.services.pr_quality_comparison import comparable_delta
    from domain.services.quality_advisory import report_state, static_reasons_for_run
    from domain.services.quality_run_results import measure_quality

    monkeypatch.setattr(database, "get_db", lambda: mock_db)
    workflow = {"path": ".github/workflows/verify.yml", "sha256": "a" * 64, "branch": "main"}
    monkeypatch.setattr(settings, "RELEASE_TRUSTED_WORKFLOW_PATH", workflow["path"])
    monkeypatch.setattr(settings, "RELEASE_TRUSTED_WORKFLOW_SHA256", workflow["sha256"])
    monkeypatch.setattr(settings, "RELEASE_TRUSTED_BUILD_REF", workflow["branch"])
    monkeypatch.setattr(settings, "RELEASE_REQUIRED_TEST_SUITES", "test-results/unit.xml")
    paths = ["measured.py"]
    sources = {"measured.py": "def value() -> int:\n    return 1\n", "requirements.txt": "packaging==24.2\n"}
    manifests = {"requirements.txt": hashlib.sha256(sources["requirements.txt"].encode()).hexdigest()}
    results = []
    for index, revision in enumerate(("1" * 40, "2" * 40), 1):
        scope = dict(project_id="p", organization_id="org", repository="owner/repo", commit_sha=revision)
        context = {**scope, "source_provenance": {"repository": scope["repository"], "source_hashes": manifests}}
        artifact = {**scope, "trusted_workflow": workflow, "workflow_conclusion": "success",
                    "verification_scope": "GITHUB_ARTIFACT_BYTES_AT_RUN", "artifact_sha256": "c" * 64,
                    "repository_id": 11, "workflow_run_id": index, "run_attempt": 1}
        def report(path, digest):
            return {"report_path": path, "report_sha256": digest * 64, "artifact_provenance": artifact}
        await mock_db.test_runs.insert_one({
            **scope, **report("unit.xml", "d"), "source": "github_actions",
            "test_suite": f"test-results-{index}-1/unit.xml",
            "tests_run": 3, "tests_passed": 2, "tests_skipped": 1, "tests_failed": 0,
            "reported_coverage": report("coverage.json", "e"),
            "quality_coverage_files": [{"path": paths[0], "covered": 2 * index, "statements": 4}],
            "quality_dependency_report": {**report("dependency-advisories.json", "f"), "manifests": manifests,
                                          "findings": []},
        })
        missing = {"coverage": "testing", "pytest": "testing", "dependency-advisories-offline": "security"}
        if worker_image:
            from intelligence.analyzers import isolated
            monkeypatch.setattr(isolated, "IMAGE", worker_image)
            context["source_files"] = sources
            context["source_provenance"] = isolated.source_provenance("p", "owner/repo", revision, sources, "org")
            evidence = await isolated.DockerQualityRunner().analyze(paths, context)
            assert evidence.execution_provenance["network"] == "none"
            assert set(evidence.tools_skipped) <= set(missing), evidence.tools_skipped
        else:
            evidence = CodeQualityEvidence(repository_id="p", commit_sha=revision, primary_language="python",
                                           files_analyzed=1, tools_executed=["ruff", "bandit"], tools_skipped=list(missing))
            for tool, dimension in missing.items():
                evidence.analysis_quality.degrade(dimension, tool, 0.10)
        partial = evidence.model_copy(deep=True)
        await attach_imported_coverage(partial, ["unmeasured.py"], {**context, "source_diagnostics": ["incomplete"]})
        assert (await measure_quality(partial, paths))["quality_analysis_status"] == "partial"
        assert partial.testing.coverage_percentage is None
        assert not partial.security.dependency_advisory_provenance
        if newer_attempt:
            await mock_db.webhook_events.insert_one({
                "project_id": "p", "org_id": "org", "source": "github", "event_type": "workflow_run",
                "payload": {"repository": {"id": 11},
                            "workflow_run": {"head_sha": revision, "id": index, "run_attempt": 2}},
            })
        await attach_imported_coverage(evidence, paths, context)
        if newer_attempt:
            assert not evidence.testing.test_count_provenance
            assert evidence.testing.coverage_percentage is None
            assert not evidence.security.dependency_advisory_provenance
            assert (await measure_quality(evidence, paths))["quality_analysis_status"] == "partial"
            continue
        assert evidence.testing.test_count_provenance["workflow_run_id"] == index
        assert (evidence.testing.total_tests, evidence.testing.passed_tests, evidence.testing.skipped_tests) == (3, 2, 1)
        assert evidence.security.dependency_advisory_provenance["manifests"] == manifests
        result = await measure_quality(evidence, paths)
        assert result["quality_analysis_status"] == "available"
        assert report_state(static_reasons_for_run(result), {"status": "completed"}) == ("complete", [])
        results.append(result)
    if not newer_attempt:
        assert comparable_delta(*results)["delta"] > 0
