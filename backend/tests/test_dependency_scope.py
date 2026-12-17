"""Scope-aware dependency evidence: applicability, measurement state, scoring and AI input.

The fixture mirrors the verified TaskFlow receipt (workflow run 46368775495, attempt 1):
two skipped pip-audit components under backend/ and one complete npm component under
frontend/ with three affected package records across four advisory IDs.
"""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from mongomock_motor import AsyncMongoMockClient

from domain.services import dependency_collection as collector
from domain.services.dependency_scope import applicable_components, measurement_state
from intelligence.evidence.models import (
    AnalysisQuality, ComplexityEvidence, CodeQualityEvidence, Finding, SecurityEvidence, SeverityEnum,
)

REV = "cd85d42324841fe7be37e92c09b559a3f4be1033"
REPOSITORY = "Mounesh05/taskflow-samanvaya-lab"
SCOPE = {"project_id": "PRJ-T", "organization_id": "ORG-T", "repository_id": 1462764893, "repository": REPOSITORY}
PIP_DEV = {"id": "969288138ac857e416fd", "tool": "pip-audit", "scope": "exact_python_pins", "status": "skipped",
           "reason": "no_exact_python_pins", "artifact_id": 15353462252,
           "inputs": {"backend/requirements-dev.txt": "530f" + "0" * 60}}
PIP = {"id": "c40f04ee535e7f8ca0ad", "tool": "pip-audit", "scope": "exact_python_pins", "status": "skipped",
       "reason": "no_exact_python_pins", "artifact_id": 15353337785,
       "inputs": {"backend/requirements.txt": "054c" + "0" * 60}}
NPM = {"id": "333d1ef58d90501f1c1d", "tool": "npm-audit", "scope": "npm_lock_inventory", "status": "complete",
       "artifact_id": 15353980756,
       "inputs": {"frontend/package-lock.json": "57cf" + "0" * 60, "frontend/package.json": "3786" + "0" * 60}}
FIX = {"package": "vitest", "version": "5.1.2", "major": True}
NPM_FINDINGS = [
    {"package": "@vitest/mocker", "severity": "medium", "direct": False, "manifest": "frontend/package-lock.json",
     "nodes": ["node_modules/@vitest/mocker"], "advisory_ids": ["GHSA-82fw-gwwq-j7x9", "GHSA-qxg6-89mg-rqv8"],
     "installations": [{"path": "node_modules/@vitest/mocker", "version": "3.2.7"}], "npm_fix": FIX},
    {"package": "tinypool", "severity": "critical", "direct": False, "manifest": "frontend/package-lock.json",
     "nodes": ["node_modules/tinypool"], "advisory_ids": ["GHSA-5gmw-xhrv-c9v3", "GHSA-85c8-ppgw-ccpr"],
     "installations": [{"path": "node_modules/tinypool", "version": "1.1.1"}], "npm_fix": FIX},
    {"package": "vitest", "severity": "critical", "direct": True, "manifest": "frontend/package-lock.json",
     "nodes": ["node_modules/vitest"], "advisory_ids": ["GHSA-5gmw-xhrv-c9v3", "GHSA-82fw-gwwq-j7x9",
                                                        "GHSA-85c8-ppgw-ccpr", "GHSA-qxg6-89mg-rqv8"],
     "installations": [{"path": "node_modules/vitest", "version": "3.2.7"}], "npm_fix": FIX},
]
PROVENANCE = {"repository": REPOSITORY, "repository_id": 1462764893, "commit_sha": REV, "workflow_run_id": 46368775495,
              "run_attempt": 1, "workflow_conclusion": "success", "artifact_id": 15353980756,
              "artifact_sha256": "c2d0c3dff1c5bd9bcdea664b4a4c131e24ad6c5fb67e0c5c8196e5870817cec7",
              "verification_scope": "GITHUB_ARTIFACT_BYTES_AT_RUN"}
NPM_REPORT = {"component_id": NPM["id"], "tool": "npm-audit", "status": "complete", "report_path": "npm-audit.json",
              "report_sha256": "f" * 64, "manifests": NPM["inputs"], "artifact_provenance": PROVENANCE,
              "remediation_checked": True, "findings": NPM_FINDINGS}

BACKEND = ["backend/app/__init__.py", "backend/app/algorithms.py", "backend/app/main.py", "backend/app/models.py",
           "backend/app/storage.py", "backend/tests/__init__.py", "backend/tests/test_algorithms.py",
           "backend/tests/test_api.py", "backend/tests/test_mongo_integration.py", "backend/tests/test_regression.py"]
FRONTEND = ["frontend/src/App.tsx", "frontend/src/algorithms.test.ts", "frontend/src/algorithms.ts",
            "frontend/src/api.ts", "frontend/src/main.tsx", "frontend/vite.config.ts"]
WHOLE = [*BACKEND, "ci/upload_junit_results.py", *FRONTEND]
COMPONENTS = [PIP_DEV, PIP, NPM]


# --------------------------------------------------------------------------- #
# Applicability rule (pure)
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("paths, expected, ungoverned", [
    (BACKEND, {PIP_DEV["id"], PIP["id"]}, 0),
    (["backend/app/algorithms.py"], {PIP_DEV["id"], PIP["id"]}, 0),
    (FRONTEND, {NPM["id"]}, 0),
    (["frontend/src/App.tsx"], {NPM["id"]}, 0),
    (["backend/app/algorithms.py", "frontend/src/App.tsx"], {PIP_DEV["id"], PIP["id"], NPM["id"]}, 0),
    (["ci/upload_junit_results.py"], set(), 1),
])
def test_taskflow_components_govern_only_their_own_sources(paths, expected, ungoverned):
    result = applicable_components(COMPONENTS, [], paths)
    assert set(result["applicable_components"]) == expected
    assert set(result["excluded_components"]) == {c["id"] for c in COMPONENTS} - expected
    assert result["ungoverned_count"] == ungoverned and result["rule"] == "nearest-manifest-v1"


def test_whole_repository_applies_every_component_once():
    result = applicable_components(COMPONENTS, [], WHOLE, repository_scope=True)
    assert result["applicable_components"] == [c["id"] for c in COMPONENTS]
    assert result["ungoverned_paths"] == ["ci/upload_junit_results.py"]


def component(identity, tool, *paths):
    return {"id": identity, "tool": tool, "inputs": {path: "0" * 64 for path in paths}, "status": "complete"}


def test_nested_shared_and_workspace_manifests_map_deterministically():
    components = [
        component("root-npm", "npm-audit", "package.json", "package-lock.json",
                  "packages/a/package.json", "packages/b/package.json"),  # workspace members
        component("web-npm", "npm-audit", "apps/web/package.json", "apps/web/package-lock.json"),
        component("root-py", "pip-audit", "requirements.txt"),
        component("api-py", "pip-audit", "services/api/requirements.txt"),
    ]
    unsupported = [{"path": "services/api/pyproject.toml", "reason": "Python project declaration"},
                   {"path": "apps/legacy/package.json", "reason": "npm package has no supported lockfile"}]

    def owners(path):
        result = applicable_components(components, unsupported, [path])
        return set(result["applicable_components"]), result["unsupported_inputs"]

    assert owners("packages/a/src/index.ts") == ({"root-npm"}, [])        # workspace member -> outer component
    assert owners("src/main.js") == ({"root-npm"}, [])                    # root manifest governs descendants
    assert owners("apps/web/src/app.tsx") == ({"web-npm"}, [])            # nearest independent package root wins
    assert owners("apps/legacy/index.js") == (set(), ["apps/legacy/package.json"])  # unsupported nearest root
    assert owners("tools/build.py") == ({"root-py"}, [])
    assert owners("services/api/app.py") == ({"api-py"}, ["services/api/pyproject.toml"])  # same-depth ambiguity
    assert owners("apps/web/server.py") == ({"root-py"}, [])              # ecosystem must match, not just directory
    # Mixed selection: union without duplicates.
    mixed = applicable_components(components, unsupported, ["apps/web/a.ts", "apps/web/b.ts", "tools/x.py"])
    assert mixed["applicable_components"] == ["web-npm", "root-py"]
    assert mixed["governed_files"] == {"web-npm": 2, "root-py": 1}


def test_measurement_state_is_scope_specific():
    def state(paths, components=COMPONENTS, reports=(NPM_REPORT,), repository=False):
        return measurement_state(applicable_components(components, [], paths, repository), components, list(reports))

    assert state(FRONTEND) == "complete"
    assert state(["frontend/src/App.tsx"]) == "complete"
    assert state(BACKEND) == "unmeasured"                    # applicable pip components were skipped
    assert state(["ci/upload_junit_results.py"]) == "unmeasured"  # no governing manifest, not zero
    assert state(WHOLE, repository=True) == "partial"
    assert state(["backend/app/main.py", "frontend/src/App.tsx"]) == "partial"
    assert state(FRONTEND, reports=()) == "unmeasured"       # no verified report for the component
    failed = {**NPM_REPORT, "artifact_provenance": {**PROVENANCE, "workflow_conclusion": "failure"}}
    assert state(FRONTEND, reports=(failed,)) == "partial"


# --------------------------------------------------------------------------- #
# Attachment, scoring and AI input against the persisted receipt shape
# --------------------------------------------------------------------------- #

@pytest.fixture
def receipt_db(monkeypatch):
    database = AsyncMongoMockClient()["dependency_scope_test"]
    monkeypatch.setattr(collector, "col", lambda name: database[name])
    monkeypatch.setattr(collector, "_repository", AsyncMock(return_value=tuple(REPOSITORY.split("/"))))
    return database


async def seed(database, reports=(NPM_REPORT,), components=COMPONENTS, revision=REV, status="partial"):
    key = collector.DependencyCollection.key(SCOPE["project_id"], SCOPE["organization_id"])
    await database[collector.CONFIGS].update_one({"_id": key}, {"$set": {
        **SCOPE, "installation_status": "installed", "policy": {"identity": "policy"}}}, upsert=True)
    await database[collector.RECEIPTS].insert_one({
        **SCOPE, "config_id": key, "policy_identity": "policy", "revision": revision, "status": status,
        "workflow_run_id": 46368775495, "run_attempt": 1, "components": list(components), "unsupported": [],
        "reports": list(reports), "completed_at": datetime.now(timezone.utc)})


def context(paths, scope="selected_files", revision=REV):
    hashes = {path: "0" * 64 for path in paths}
    hashes.update({path: digest for item in COMPONENTS for path, digest in item["inputs"].items()})
    return {"project_id": SCOPE["project_id"], "organization_id": SCOPE["organization_id"], "commit_sha": revision,
            "coverage_scope": scope, "source_provenance": {
                "repository": REPOSITORY, "method": "github-contents-v1", "revision": revision,
                "project_id": SCOPE["project_id"], "organization_id": SCOPE["organization_id"], "source_hashes": hashes}}


CLIENT = SimpleNamespace(get_repository=AsyncMock(return_value={"id": 1462764893, "full_name": REPOSITORY}))


def snapshot_evidence(paths, languages, findings=(), security=None):
    return CodeQualityEvidence(
        repository_id=SCOPE["project_id"], commit_sha=REV, primary_language=languages[0], detected_languages=languages,
        files_analyzed=len(paths), static_findings=list(findings), security=security or SecurityEvidence(),
        complexity=ComplexityEvidence(average_complexity=2.19, max_complexity=20, maintainability_index=68.15),
        tools_executed=["ruff", "mypy", "bandit", "lizard", "radon"],
        tools_skipped=["dependency-advisories-offline", "coverage"],
        execution_provenance={"method": "quality-snapshot-v1"}, analysis_quality=AnalysisQuality())


async def attach(paths, languages, scope="selected_files", **kwargs):
    evidence = snapshot_evidence(paths, languages, **kwargs)
    await collector.attach_collected_dependencies(evidence, context(paths, scope), client=CLIENT,
                                                  paths=None if scope is None else paths)
    return evidence


@pytest.mark.asyncio
async def test_backend_selection_is_not_penalised_by_frontend_npm_findings(receipt_db):
    """Regression for RUN-6CDEA3A21034: selecting backend/ applied all frontend npm findings."""
    await seed(receipt_db)
    evidence = await attach(BACKEND, ["python"])
    assert evidence.security.dependency_vulnerabilities == []
    assert evidence.security.dependency_advisory_provenance == {}
    assert "dependency-advisories-offline" in evidence.tools_skipped  # still unmeasured, not zero
    scope = evidence.security.dependency_scope
    assert scope["state"] == "unmeasured" and scope["excluded_package_records"] == 3
    assert {item["id"] for item in scope["components"] if item["applicable"]} == {PIP["id"], PIP_DEV["id"]}


@pytest.mark.asyncio
async def test_frontend_selection_receives_complete_verified_npm_evidence(receipt_db):
    await seed(receipt_db)
    evidence = await attach(["frontend/src/App.tsx"], ["typescript"])
    assert sorted(item["package"] for item in evidence.security.dependency_vulnerabilities) == [
        "@vitest/mocker", "tinypool", "vitest"]
    provenance = evidence.security.dependency_advisory_provenance
    assert provenance["scope"] == "complete" and [c["id"] for c in provenance["components"]] == [NPM["id"]]
    assert "dependency-advisories-offline" not in evidence.tools_skipped
    assert "dependency-advisories:github-actions" in evidence.tools_executed


@pytest.mark.asyncio
@pytest.mark.parametrize("paths, scope", [(WHOLE, "repository"), (["backend/app/main.py", "frontend/src/api.ts"], "selected_files")])
async def test_whole_repository_and_mixed_selection_are_partial_without_duplicates(receipt_db, paths, scope):
    await seed(receipt_db)
    evidence = await attach(paths, ["python", "typescript"], scope=scope)
    packages = [item["package"] for item in evidence.security.dependency_vulnerabilities]
    assert sorted(packages) == ["@vitest/mocker", "tinypool", "vitest"]  # three exposures, none duplicated
    ids = {identifier for item in evidence.security.dependency_vulnerabilities for identifier in item["advisory_ids"]}
    assert len(ids) == 4
    assert evidence.security.dependency_advisory_provenance["scope"] == "partial"
    assert "dependency-advisories:github-actions-partial" in evidence.tools_executed


@pytest.mark.asyncio
async def test_wrong_revision_receipt_is_never_attached(receipt_db):
    await seed(receipt_db, revision="1" * 40)
    evidence = await attach(FRONTEND, ["typescript"])
    assert evidence.security.dependency_vulnerabilities == [] and evidence.security.dependency_scope == {}


@pytest.mark.asyncio
async def test_complete_clean_audit_is_a_measured_zero(receipt_db):
    await seed(receipt_db, reports=({**NPM_REPORT, "findings": []},))
    evidence = await attach(FRONTEND, ["typescript"])
    assert evidence.security.dependency_vulnerabilities == []
    assert evidence.security.dependency_advisory_provenance["scope"] == "complete"
    assert "dependency-advisories-offline" not in evidence.tools_skipped


def taskflow_findings():
    def finding(identity, rule, tool, severity, path, line, category="type"):
        return Finding(id=identity, rule_id=rule, source_tool=tool, severity=severity, category=category,
                       file_path=path, line_number=line, message=rule)
    static = [finding("F1", "MYPY-assignment", "mypy", SeverityEnum.HIGH, "ci/upload_junit_results.py", 24),
              finding("F2", "MYPY-call-overload", "mypy", SeverityEnum.HIGH, "ci/upload_junit_results.py", 38),
              finding("F3", "TSC-REPO-TS2688", "tsc-repo-wide", SeverityEnum.HIGH, "frontend/tsconfig.json", None),
              finding("F4", "TSC-REPO-TS2688", "tsc-repo-wide", SeverityEnum.HIGH, "frontend/tsconfig.json", None),
              *[finding(f"F{5 + i}", "MYPY-import-not-found", "mypy", SeverityEnum.INFO, path, 4)
                for i, path in enumerate(BACKEND[1:8])]]
    bandit = [finding("B1", "BANDIT-B314", "bandit", SeverityEnum.MEDIUM, "ci/upload_junit_results.py", 61, "security"),
              finding("B2", "BANDIT-B310", "bandit", SeverityEnum.MEDIUM, "ci/upload_junit_results.py", 95, "security"),
              finding("B3", "BANDIT-B405", "bandit", SeverityEnum.LOW, "ci/upload_junit_results.py", 8, "security")]
    return static, SecurityEvidence(medium_count=2, low_count=1, findings=bandit)


@pytest.fixture
def default_policy(monkeypatch):
    from core import database
    monkeypatch.setattr(database, "col", lambda name: AsyncMongoMockClient()["policy"][name])
    monkeypatch.setattr(database, "get_db", lambda: AsyncMongoMockClient()["policy"])


@pytest.mark.asyncio
async def test_scores_reproduce_history_and_follow_the_applicable_scope(receipt_db, default_policy):
    """Independent reconciliation: RUN-094AA4D42BE4 and the corrected backend score."""
    from domain.services.quality_run_results import measure_quality
    await seed(receipt_db)
    static, security = taskflow_findings()
    whole = await attach(WHOLE, ["python", "typescript"], scope="repository", findings=static, security=security)
    result = await measure_quality(whole, WHOLE)
    components = result["score_explanation"]["static_security_components"]
    assert components == {"static_findings": 10, "security_findings": 4, "dependency_exposures": 22}
    assert result["score_explanation"]["weighted_penalty"] == 12.0
    assert (result["quality_score"], result["risk_score"]) == (88, 21)  # 34 when missing coverage still added 12.6
    explanation = result["risk_score_explanation"]
    contributions = {row["dimension"]: round(row["contribution"], 2) for row in explanation["dimensions"]}
    assert contributions["dependency_vulnerabilities"] == 9.0 and contributions["test_coverage_gap"] == 0
    assert contributions["security_findings"] == 2.5 and explanation["base_risk"] == 10
    assert result["measurement_status"]["dependency_evidence"]["state"] == "partial"

    backend = await attach(BACKEND, ["python"], findings=[f for f in static if f.file_path in BACKEND])
    result = await measure_quality(backend, BACKEND)
    assert result["score_explanation"]["static_security_components"]["dependency_exposures"] == 0
    assert result["quality_score"] == 100  # no actionable static, security or applicable dependency finding
    gamma = next(row for row in result["risk_score_explanation"]["dimensions"]
                 if row["dimension"] == "dependency_vulnerabilities")
    assert gamma["measured"] is False and gamma["contribution"] == 0  # unmeasured, not a measured zero
    assert result["risk_dimensions"]["dependency_vulnerabilities"] is None
    assert result["risk_score"] == 10  # base only: missing coverage is not scored
    assert result["quality_gate"]["status"] == "not_verified"
    assert result["measurement_status"]["dependency_evidence"] == {
        "state": "unmeasured", "scope_state": "unmeasured", "applicable_components": 2, "measured_components": 0,
        "unmeasured_reasons": ["no_exact_python_pins"], "unsupported_inputs": [], "ungoverned_count": 0,
        "evidence_recorded": True}

    frontend = await attach(FRONTEND, ["typescript"], findings=[f for f in static if f.source_tool == "tsc-repo-wide"])
    result = await measure_quality(frontend, FRONTEND)
    assert result["score_explanation"]["static_security_components"] == {
        "static_findings": 0, "security_findings": 0, "dependency_exposures": 22}
    assert result["risk_dimensions"]["dependency_vulnerabilities"] == 60.0
    assert result["measurement_status"]["dependency_evidence"]["state"] == "complete"
    assert "dependency-advisories-offline" not in result["tools_skipped"]


@pytest.mark.asyncio
async def test_ai_input_and_recommendations_respect_the_scope(receipt_db, default_policy):
    from domain.services.internal_agent_adapter import grounded_interpretation
    from domain.services.quality_interpretation import build_request
    from domain.services.quality_run_results import measure_quality, quality_findings
    await seed(receipt_db)
    for paths, languages, expected in ((BACKEND, ["python"], []),
                                       (FRONTEND, ["typescript"], ["vitest"])):
        evidence = await attach(paths, languages)
        result = await measure_quality(evidence, paths)
        request = build_request(SCOPE["project_id"], REV, evidence, quality_findings(evidence), result)
        package = request["package"]
        assert package["dependency_scope"]["applicable_components"] == evidence.security.dependency_scope["applicable_components"]
        interpretation = grounded_interpretation({"status": "completed", "analysis": "x", "recommendations": [],
                                                  "critical_issues": [], "errors": []}, package)
        suggestions = interpretation["advisory"]["suggestions"]
        assert [item.get("package") for item in suggestions] == expected
        if expected:  # grouped Vitest guidance stays a labelled, deterministic major-version candidate
            assert suggestions[0]["source"] == "deterministic" and suggestions[0]["related_packages"]
            assert "major-version change" in suggestions[0]["action"] and "5.1.2" in suggestions[0]["action"]
            assert len(suggestions[0]["advisory_ids"]) == 4
        else:
            assert "vitest" not in str(interpretation).lower()
