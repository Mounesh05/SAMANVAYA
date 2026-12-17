"""CI test-result ingestion for the QA dashboard."""

import hashlib
import hmac
import json
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from pymongo.errors import DuplicateKeyError

from core.config import settings
from core.ci_credentials import project_ci_token
from core.database import col
from core.dependencies import get_current_user, require_permission
from core.permissions import Permission

router = APIRouter(tags=["QA Test Results"])


class ActionsReportImportRequest(BaseModel):
    pr_number: int = Field(ge=1, strict=True)
    workflow_run_id: int = Field(ge=1, strict=True)


@router.post('/projects/{project_id}/import-actions-results')
async def import_actions_results(project_id: str, request: ActionsReportImportRequest,
                                 user: dict = Depends(require_permission(Permission.MANAGE_TEST_AUTOMATION))):
    """Read existing exact-revision JUnit/coverage artifacts; never write to GitHub."""
    from domain.services.actions_report_import import ActionsReportImporter
    return await ActionsReportImporter().import_run(project_id, request.pr_number, request.workflow_run_id, user)


class TestRunSubmission(BaseModel):
    project_id: str = Field(..., min_length=1)
    repository: str = Field(..., min_length=1)
    branch: str = Field(..., min_length=1)
    commit_sha: str = Field(..., min_length=7, max_length=64)
    test_suite: str = Field(..., min_length=1)
    tests_run: int = Field(..., ge=0)
    tests_passed: int = Field(..., ge=0)
    tests_failed: int = Field(..., ge=0)
    tests_skipped: int = Field(default=0, ge=0)
    duration_seconds: float | None = Field(default=None, ge=0)
    status: str = Field(..., pattern="^(passed|failed|error|cancelled|skipped)$")
    failed_test_names: list[Annotated[str, Field(pattern=r'^[A-Za-z_][A-Za-z0-9_.-]{0,119}$')]] = Field(
        default_factory=list, max_length=5,
    )
    created_at: datetime | None = None
    
    # GitHub Actions metadata
    source: str = Field(default="github_actions")
    pr_number: int | None = Field(default=None, ge=1)
    workflow_run_id: str | None = Field(default=None, max_length=100)
    workflow_name: str | None = Field(default=None, max_length=200)
    run_attempt: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_counts(self):
        if self.tests_passed + self.tests_failed > self.tests_run:
            raise ValueError("tests_passed + tests_failed cannot exceed tests_run")
        if self.status == "passed" and self.tests_failed:
            # v4 CI-11: a report cannot claim success while counting failures.
            raise ValueError("passed status cannot report failed tests")
        if self.failed_test_names and not self.tests_failed:
            raise ValueError('Failed test names require a failed test count')
        return self


def _record_id(submission: TestRunSubmission) -> str:
    """Generate idempotency key including workflow run details."""
    if submission.workflow_run_id and submission.run_attempt:
        # Use workflow run ID + attempt for GitHub Actions runs
        key = "|".join([
            submission.repository,
            submission.workflow_run_id,
            str(submission.run_attempt),
            submission.test_suite
        ])
    else:
        # Fallback to commit-based key for other sources
        key = "|".join([
            submission.repository,
            submission.commit_sha,
            submission.test_suite
        ])
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _verify_ci_token(token: str | None, submission: TestRunSubmission) -> str:
    configured = settings.QA_TEST_RESULTS_TOKEN
    if not configured:
        raise HTTPException(
            status_code=503,
            detail="QA test-result ingestion is not configured",
        )
    supplied = (token or "").encode()
    if hmac.compare_digest(supplied, project_ci_token(submission.project_id, submission.repository).encode()):
        return "project_ci_token"
    if hmac.compare_digest(supplied, configured.encode()):
        return "legacy_submission"
    raise HTTPException(status_code=401, detail="Invalid test-result token")


@router.post("/test-runs", status_code=201)
async def submit_test_run(
    submission: TestRunSubmission,
    x_test_results_token: str | None = Header(None, alias="X-Test-Results-Token"),
):
    """Store one CI test result. Safe to retry for the same commit and suite."""
    provenance = _verify_ci_token(x_test_results_token, submission)
    
    # Only repositories with CI enabled for this project may report results.
    # (Bug sweep: results for a project with no CI configuration used to be
    # accepted from any repository.)
    ci_configs = await col("qa_ci_configs").find({"project_id": submission.project_id}).to_list(length=None)
    allowed_repos = {config["repository"].casefold() for config in ci_configs
                     if config.get("enabled", True) is True and isinstance(config.get("repository"), str)}
    if not allowed_repos:
        raise HTTPException(
            status_code=403,
            detail="CI is not enabled for this project, so it cannot receive test results",
        )
    if submission.repository.casefold() not in allowed_repos:
        raise HTTPException(
            status_code=403,
            detail=f"Repository {submission.repository} is not authorized for this project"
        )

    now = datetime.now(timezone.utc)
    empty_fields = set() if submission.failed_test_names else {'failed_test_names'}
    document = submission.model_dump(mode="json", exclude=empty_fields)
    document["id"] = _record_id(submission)
    document["created_at"] = (
        submission.created_at.isoformat() if submission.created_at else now.isoformat()
    )
    document["received_at"] = now.isoformat()
    if submission.status == "passed" and submission.tests_passed == 0:
        # v4 CI-09: nothing passed (every test skipped, or none ran), so this is not
        # a successful run. Keep what CI claimed for audit.
        document["status"], document["reported_status"] = "skipped", "passed"

    document["ingestion_provenance"] = provenance
    if provenance == "project_ci_token":
        identity = json.dumps(["qa-upload-v1", submission.project_id, submission.repository.casefold(),
                               submission.workflow_run_id, submission.run_attempt, submission.test_suite,
                               submission.commit_sha if not submission.workflow_run_id else None])
        document["id"] = hashlib.sha256(identity.encode()).hexdigest()
        record = submission.model_dump(mode="json", exclude={"created_at", *empty_fields})
        record["repository"] = submission.repository.casefold()
        digest = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
        try:
            await col("test_runs").update_one({"_id": document["id"], "submission_digest": digest},
                                             {"$setOnInsert": document}, upsert=True)
        except DuplicateKeyError:
            raise HTTPException(409, "This workflow attempt already recorded a different report for the suite") from None
    else:
        await col("test_runs").replace_one({"id": document["id"]}, document, upsert=True)
    return {
        "id": document["id"],
        "status": "accepted",
        "message": "Test result stored",
    }


@router.get("/test-runs")
async def list_test_runs(
    project_id: str = Query(..., min_length=1),
    source: str | None = Query(None, max_length=50),
    branch: str | None = Query(None, max_length=200),
    limit: int = Query(50, ge=1, le=200),
    user: dict = Depends(get_current_user),
):
    """CI test results for one project, newest first (QA dashboard).

    Bug sweep: the QA dashboard called this route but it did not exist, so the
    test-run list always failed. Access follows the QA project rules (the
    caller must be able to open the project's QA data).
    """
    from domain.services.qa_service import QAService

    await QAService().accessible_project(user, project_id)
    query: dict = {"project_id": project_id}
    if source:
        query["source"] = source
    if branch:
        query["branch"] = branch
    runs = await (
        col("test_runs").find(query, {"_id": 0, "failed_test_names": 0}).sort("received_at", -1).limit(limit).to_list(length=limit)
    )
    return {"project_id": project_id, "runs": runs, "count": len(runs)}


@router.post('/projects/{project_id}/sync-test-results')
async def sync_test_results(project_id: str, user: dict = Depends(require_permission(Permission.MANAGE_TEST_AUTOMATION))):
    from domain.services.qa_project_ci import sync_project_test_results

    return await sync_project_test_results(project_id, user)


async def _failed_github_run(record_id: str, project_id: str, user: dict) -> tuple[dict, str]:
    from domain.services.qa_service import QAService

    await QAService().accessible_project(user, project_id)
    run = await col('test_runs').find_one({
        'id': record_id, 'project_id': project_id, 'source': 'github_actions',
        'status': {'$in': ['failed', 'error']},
    })
    if not run:
        raise HTTPException(404, 'Failed GitHub Actions result not found')
    return run, QAService._org_id(user)


@router.get('/test-runs/{record_id}/failure-details')
async def test_run_failure_details(
    record_id: str,
    project_id: str = Query(..., min_length=1),
    user: dict = Depends(get_current_user),
):
    from domain.services.qa_failure_cache import can_analyze_qa_failure, read_qa_failure_analysis
    from integrations.github.qa_failure_details import get_qa_failure_details

    run, organization_id = await _failed_github_run(record_id, project_id, user)
    details = await read_qa_failure_analysis(run, organization_id) if can_analyze_qa_failure(user) else None
    if details is None:
        details = await get_qa_failure_details(run)
    return {**details, 'reported_tests': run.get('failed_test_names', [])}


@router.post('/test-runs/{record_id}/failure-details/analyze')
async def analyze_test_run_failure(
    record_id: str,
    project_id: str = Query(..., min_length=1),
    user: dict = Depends(require_permission(Permission.ANALYZE_CICD_LOGS)),
):
    from domain.services.qa_failure_cache import analyze_or_reuse_qa_failure, can_analyze_qa_failure

    if not can_analyze_qa_failure(user):
        raise HTTPException(403, 'Insufficient permissions for technical AI analysis')
    run, organization_id = await _failed_github_run(record_id, project_id, user)
    return await analyze_or_reuse_qa_failure(run, organization_id)
