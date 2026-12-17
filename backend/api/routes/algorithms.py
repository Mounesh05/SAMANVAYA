"""Project-authorized, evidence-first function inspection and comparisons."""

import asyncio

from core.permissions import Permission, get_user_permissions
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query

from core.authorization import verify_project_access
from core.config import settings
from core.dependencies import get_current_user
from domain.schemas.algorithm_benchmark import BenchmarkFeedback, BenchmarkRequest, StructureRequest
from domain.schemas.decision_policy import ReevaluationRequest
from domain.services.algorithm_benchmark_service import AlgorithmBenchmarkService, BenchmarkBusy
from repositories.project_repository import ProjectRepository
from intelligence.algorithms.runner import BenchmarkFailure, BenchmarkUnavailable
from intelligence.algorithms.structure import analyze_python
from intelligence.analyzers.common.secrets_scanner import first_secret
from domain.schemas.behavioral_compatibility import ContractProposal, ContractApproval, BehavioralComparisonRequest
from domain.services.function_contract_service import FunctionContractService
from domain.services.behavioral_compatibility_service import BehavioralCompatibilityService
from intelligence.algorithms.compatibility import provisional_relationships
from core.database import col
from domain.services.requirement_discovery_service import RequirementDiscoveryService
from domain.schemas.requirement_discovery import RequirementDiscoveryRequest, RequirementSourceProposal, RequirementReview

import logging

logger = logging.getLogger(__name__)
from domain.services.algorithm_requirement_lifecycle import ReviewAction, transition

router = APIRouter()
requirement_service = RequirementDiscoveryService()
service = AlgorithmBenchmarkService(requirements=requirement_service)
contract_service = FunctionContractService()


def normalized_role(user):
    role = user.get("role", user.get("organizational_role", ""))
    return role.upper() if isinstance(role, str) else ""


async def engineering_user(user: dict = Depends(get_current_user)):
    if Permission.USE_ENGINEERING_INTELLIGENCE not in get_user_permissions(
            normalized_role(user), user.get("is_admin", False), user.get("designation")):
        raise HTTPException(status_code=403, detail="Engineering project access is required")
    identity = user.get("employee_id") or user.get("sub")
    if not isinstance(identity, str) or not identity.strip():
        raise HTTPException(status_code=403, detail="An authenticated user identity is required")
    return user


async def project_access(user, project_id):
    # The shared helper bypasses existence for CEO and currently grants PM access
    # across orgs. Keep this new evidence store scoped to an actual project/org.
    # v4 BASE-04: a caller without an organisation is refused before any lookup,
    # and another organisation's project looks exactly like a missing one.
    org_id = user.get("org_id")
    if not isinstance(org_id, str) or not org_id.strip():
        raise HTTPException(status_code=403, detail="Your account has no organization")
    project = await ProjectRepository().find_by_id(project_id)
    if project is None or org_id != project.get("org_id"):
        raise HTTPException(status_code=404, detail="Project not found")
    await verify_project_access({**user, "role": normalized_role(user)}, project_id)


async def authorized_run(run_id, user):
    missing = HTTPException(status_code=404, detail="Benchmark run not found")
    if not user.get("org_id"):
        raise HTTPException(status_code=403, detail="Organization identity required")
    owner = await service.collection.find_one({"run_id": run_id}, {"project_id": 1})
    if not owner:
        raise missing
    try:
        await project_access(user, owner["project_id"])
    except HTTPException as error:
        if error.status_code in (403, 404):
            raise missing from error
        raise
    document = await service.get(run_id)
    if document is None or document["project_id"] != owner["project_id"]:
        raise missing
    return document


async def reviewed_record(collection, identity, user, detail):
    missing = HTTPException(status_code=404, detail=detail)
    if not user.get("org_id"):
        raise HTTPException(status_code=403, detail="Organization identity required")
    query = {**identity, "organization_id": user["org_id"]}
    owner = await collection.find_one(query, {"project_id": 1})
    if not owner:
        raise missing
    try:
        await project_access(user, owner["project_id"])
    except HTTPException as error:
        if error.status_code in (403, 404):
            raise missing from error
        raise
    doc = await collection.find_one({**query, "project_id": owner["project_id"]}, {"_id": 0})
    if not doc:
        raise missing
    return doc


@router.get("/availability")
async def availability(user: dict = Depends(get_current_user)):
    if not settings.ALGORITHM_BENCHMARK_ENABLED:
        return {"available": False, "environment": {},
                "error": "Benchmark execution is disabled. Build the worker images and set "
                         "ALGORITHM_BENCHMARK_ENABLED=true on an isolated benchmark backend."}
    return await service.runner.availability()


@router.post("/structure")
async def inspect_structure(body: StructureRequest, user: dict = Depends(engineering_user)):
    await project_access(user, body.project_id)
    if body.language == "python":
        structures = await asyncio.to_thread(
            lambda: {candidate.name: analyze_python(candidate.source, candidate.entrypoint)
                     for candidate in body.candidates}
        )
        return {"structural_analysis": structures, "execution_performed": False, "environment": {}}
    if not settings.ALGORITHM_BENCHMARK_ENABLED:
        raise HTTPException(status_code=503, detail="JS/TS AST inspection requires enabled Docker workers")
    try:
        report = await service.runner.analyze(body.model_dump())
    except BenchmarkUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BenchmarkFailure as exc:
        raise HTTPException(status_code=502, detail="Structural worker failed; check container setup") from exc
    return {"structural_analysis": {row["candidate"]: row["structure"] for row in report["results"]},
            "execution_performed": False, "environment": report["environment"]}


def reject_credentials(candidates):
    """Submitted source is stored verbatim for the worker, so refuse it before storage if it holds a credential."""
    for candidate in candidates:
        found = first_secret(candidate.get("source") or "")
        if found:
            raise HTTPException(status_code=422, detail=f"Candidate '{candidate.get('name')}' source appears to contain a "
                                f"credential ({found}). Remove it and submit again; nothing was stored.")


@router.post("/runs", status_code=202)
async def start_run(body: BenchmarkRequest, background_tasks: BackgroundTasks,
                    user: dict = Depends(engineering_user)):
    await project_access(user, body.project_id)
    if not settings.ALGORITHM_BENCHMARK_ENABLED:
        raise HTTPException(status_code=503, detail="Algorithm benchmarks are disabled by the administrator")
    request = body.model_dump()
    reject_credentials(request["candidates"])
    try:
        result = await service.create(request, user)
    except BenchmarkBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    background_tasks.add_task(service.execute, result["run_id"])
    return result


@router.get("/runs/{run_id}")
async def get_run(run_id: str, user: dict = Depends(get_current_user)):
    return await authorized_run(run_id, user)


@router.get("/projects/{project_id}/history")
async def history(project_id: str, limit: int = Query(default=10, ge=1, le=50),
                  user: dict = Depends(get_current_user)):
    await project_access(user, project_id)
    return {"history": await service.history(project_id, limit)}


@router.get("/runs/{run_id}/compatible-history")
async def compatible_history(run_id: str, limit: int = Query(default=10, ge=1, le=50),
                             user: dict = Depends(get_current_user)):
    document = await authorized_run(run_id, user)
    return {"history": await service.compatible_history(document, limit), "historical_only": True,
            "limitations": ["Declared contract compatibility does not prove semantic equivalence.",
                            "Different workloads or environments cannot establish a fresh speed comparison."]}


@router.post("/runs/{run_id}/feedback")
async def feedback(run_id: str, body: BenchmarkFeedback, user: dict = Depends(engineering_user)):
    document = await authorized_run(run_id, user)
    if document["status"] != "completed" or not (document.get("recommendation") or document.get("decision")):
        raise HTTPException(status_code=409, detail="Feedback requires a completed comparison")
    return await service.feedback(document, body.model_dump(), user)


@router.post("/runs/{run_id}/reevaluate")
async def reevaluate(run_id: str, body: ReevaluationRequest, user: dict = Depends(engineering_user)):
    document = await authorized_run(run_id, user)
    if document["status"] != "completed":
        raise HTTPException(status_code=409, detail="Reevaluation requires a completed run")
    try:
        return await service.reevaluate(run_id, body.decision_policy.model_dump(), user)
    except BenchmarkBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/runs/{run_id}/advisory")
async def retry_benchmark_advisory(run_id: str, user: dict = Depends(engineering_user)):
    document = await authorized_run(run_id, user)
    if document["status"] not in {"completed", "failed", "unavailable"}:
        raise HTTPException(status_code=409, detail="Wait for deterministic execution to finish")
    from agents.algorithm_agent import generate
    return await generate(service.collection, document, "benchmark")


@router.post("/runs/{run_id}/explanation")
async def explanation(run_id: str, user: dict = Depends(engineering_user)):
    document = await authorized_run(run_id, user)
    if document["status"] != "completed" or not (document.get("recommendation") or document.get("decision")):
        raise HTTPException(status_code=409, detail="Explanations require a completed comparison")
    return await service.explain(document)


@router.post("/contracts", status_code=201)
async def propose_contract(body: ContractProposal, user: dict = Depends(engineering_user)):
    await project_access(user, body.project_id)
    try:
        return await contract_service.propose(body.model_dump(), user)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/contracts/{contract_id}")
async def read_contract(contract_id: str, user: dict = Depends(get_current_user)):
    return await reviewed_record(contract_service.collection, {"contract_id": contract_id}, user,
                                 "Functional contract not found")


async def continue_approved_analysis(approved):
    # Approval remains committed if GitHub or the local worker is unavailable.
    try:
        from domain.services.github_api_service import GitHubAPIService
        from domain.services.pr_algorithm_intelligence_service import PRAlgorithmIntelligenceService
        from domain.services.algorithm_approval_recovery import dispatch_page
        workflow = PRAlgorithmIntelligenceService(GitHubAPIService())
        key = "contract_id" if "contract_id" in approved else "source_id"
        collection = contract_service.collection if key == "contract_id" else requirement_service.collection("algorithm_requirement_sources")
        await dispatch_page(workflow, collection, {key: approved[key]})
    except Exception:
        logger.exception("Approval continuation deferred to persisted recovery")


async def review_requirement(collection, document, body, user, is_contract):
    try:
        reviewed = await transition(collection, document, body.model_dump(), user, is_contract)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if reviewed["status"] == "REVOKED":
        # Conservative invalidation: project results may depend on revoked authority.
        await col("recommendations").update_many({"project_id": reviewed["project_id"], "generated_by": "pr-algorithm-intelligence-v1"},
            {"$set": {"status": "obsolete", "historical_only": True}})
        await col("code_quality_runs").update_many({"project_id": reviewed["project_id"],
            "organization_id": reviewed["organization_id"], "kind": "pr_algorithm_intelligence"},
            {"$set": {"authority_review_required": True, "report_status": "incomplete"}})
    return reviewed


@router.post("/contracts/{contract_id}/review-action")
async def review_contract(contract_id: str, body: ReviewAction, user: dict = Depends(engineering_user)):
    document = await read_contract(contract_id, user)
    return await review_requirement(contract_service.collection, document, body, user, True)


@router.post("/requirements/sources/{source_id}/review-action")
async def review_source(source_id: str, body: ReviewAction, user: dict = Depends(engineering_user)):
    document = await reviewed_record(requirement_service.collection("algorithm_requirement_sources"),
                                     {"source_id": source_id}, user, "Requirement source not found")
    return await review_requirement(requirement_service.collection("algorithm_requirement_sources"), document, body, user, False)


@router.post("/contracts/{contract_id}/approve")
async def approve_contract(contract_id: str, body: ContractApproval, user: dict = Depends(engineering_user),
                           background_tasks: BackgroundTasks = None):
    document = await read_contract(contract_id, user)
    try:
        approved = await contract_service.approve(document, body.model_dump(), user)
        if background_tasks is not None:
            background_tasks.add_task(continue_approved_analysis, approved)
        return approved
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/compatibility/runs", status_code=202)
async def start_compatibility(body: BehavioralComparisonRequest, background_tasks: BackgroundTasks,
                              user: dict = Depends(engineering_user)):
    await project_access(user, body.project_id)
    reject_credentials([body.previous.model_dump(), body.current.model_dump()])
    try:
        # Missing/proposed/conflicting contracts can be reported without executing
        # code, even when benchmarking is disabled.
        resolution = await contract_service.resolve(body.project_id, body.contract_ids)
        if resolution["status"] == "APPROVED" and resolution.get("validator_available") and not settings.ALGORITHM_BENCHMARK_ENABLED:
            raise HTTPException(status_code=503, detail="Isolated workers must be enabled for approved-contract validation")
        result = await BehavioralCompatibilityService(service, contract_service).create(body.model_dump(), user)
    except BenchmarkBusy as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if result["status"] == "pending":
        background_tasks.add_task(service.execute, result["run_id"])
    return result


@router.get("/compatibility/relationships")
async def candidate_relationships(project_id: str, previous_run_id: str, current_run_id: str,
                                   user: dict = Depends(get_current_user)):
    await project_access(user, project_id)
    snapshots = []
    for run_id in (previous_run_id, current_run_id):
        run = await col("code_quality_runs").find_one({"run_id": run_id, "repository_id": project_id}, {"_id": 0})
        if run is None:
            raise HTTPException(status_code=404, detail="Project discovery snapshot not found")
        snapshots.append(run.get("function_discovery", {}))
    approved = await contract_service.collection.find({"organization_id": user["org_id"], "project_id": project_id, "status": "APPROVED"}, {"_id": 0}).limit(100).to_list(100)
    return {"relationships": provisional_relationships(*snapshots, previous_run_id, current_run_id, approved),
            "status": "PROVISIONAL", "execution_performed": False}


@router.get("/compatibility/functions/{function_id}/history")
async def function_compatibility_history(function_id: str, project_id: str,
                                         user: dict = Depends(get_current_user)):
    await project_access(user, project_id)
    query = {"project_id": project_id, "kind": "behavioral_compatibility", "$or": [
        {"request.compatibility_context.previous.function_reference.function_id": function_id},
        {"request.compatibility_context.current.function_reference.function_id": function_id},
    ]}
    docs = await service.collection.find(query, {"_id": 0, "run_id": 1, "status": 1, "behavioral_compatibility": 1}).sort("created_at", -1).limit(10).to_list(10)
    return {"history": docs, "historical_only": True}


@router.get("/projects/{project_id}/contracts")
async def list_contracts(project_id: str, user: dict = Depends(get_current_user)):
    await project_access(user, project_id)
    return {"contracts": await contract_service.collection.find({"organization_id": user["org_id"], "project_id": project_id}, {"_id": 0}).limit(100).to_list(100)}


@router.post("/requirements/discover")
async def discover_requirements(body: RequirementDiscoveryRequest, user: dict = Depends(engineering_user)):
    await project_access(user, body.project_id)
    try:
        return await requirement_service.discover(body.project_id, body.context.model_dump())
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/requirements/sources", status_code=201)
async def propose_requirement_source(body: RequirementSourceProposal, user: dict = Depends(engineering_user)):
    await project_access(user, body.project_id)
    try:
        return await requirement_service.propose(body.model_dump(), user)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/projects/{project_id}/requirement-sources")
async def list_requirement_sources(project_id: str, user: dict = Depends(engineering_user)):
    await project_access(user, project_id)
    return {"sources": await requirement_service.collection("algorithm_requirement_sources").find({"organization_id": user["org_id"], "project_id": project_id}, {"_id": 0}).limit(32).to_list(32)}


@router.post("/requirements/sources/{source_id}/approve")
async def approve_requirement_source(source_id: str, body: RequirementReview, user: dict = Depends(engineering_user),
                                     background_tasks: BackgroundTasks = None):
    document = await reviewed_record(requirement_service.collection("algorithm_requirement_sources"),
                                     {"source_id": source_id}, user, "Requirement source not found")
    try:
        approved = await requirement_service.approve(document, body.model_dump(), user)
        if background_tasks is not None:
            background_tasks.add_task(continue_approved_analysis, approved)
        return approved
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/pr-intelligence")
async def pr_intelligence_history(project_id: str | None = None, pr_id: str | None = None, run_id: str | None = None,
                                  user: dict = Depends(engineering_user)):
    if not user.get("org_id"):
        raise HTTPException(status_code=403, detail="Organization identity required")
    if project_id:
        await project_access(user, project_id)
        projects = [project_id]
    else:
        projects = []
        available = await col("projects").find({"org_id": user.get("org_id")}, {"id": 1}).limit(100).to_list(100)
        for project in available:
            try:
                await project_access(user, project["id"])
                projects.append(project["id"])
            except HTTPException as error:
                if error.status_code != 403:
                    raise
    from domain.services.pr_algorithm_intelligence_service import expire_pr_jobs, recommendation_status
    # Reads also expire interrupted local continuations, without replaying code.
    await expire_pr_jobs(col("code_quality_runs"), col("pull_requests"), project_ids=projects)
    query = {"kind": "pr_algorithm_intelligence", "organization_id": user["org_id"], "project_id": {"$in": projects}}
    if run_id:
        query["run_id"] = run_id
    if pr_id:
        query["pr_id"] = pr_id
    rows = await col("code_quality_runs").find(query, {"_id": 0, "function_discovery": 0, "files": 0}).sort("created_at", -1).limit(30).to_list(30)
    # Only the latest revision is actionable. Earlier records remain historical.
    for row in rows:
        pr = await col("pull_requests").find_one({"id": row["pr_id"], "project_id": row["project_id"]})
        row["historical_only"] = bool(row.get("authority_review_required")) or row["status"] == "superseded" or not pr or pr.get("status") != "open" or pr.get("head_sha") != row["head_sha"] or pr.get("algorithm_intelligence_run_id") != row["run_id"]
        for function in row.get("functions", []):
            # Normalize the legacy sentinel only in the public projection.
            for container in (function, function.get("static"), function.get("static_previous")):
                cost = (container or {}).get("complexity")
                if isinstance(cost, dict) and cost.get("confidence") == "none":
                    cost["confidence"] = None
            if not function.get("benchmark_run_id") or function.get("mode") == "A":
                continue
            benchmark = await col("algorithm_benchmark_runs").find_one({"run_id": function["benchmark_run_id"], "project_id": row["project_id"]},
                {"behavioral_compatibility.status": 1, "decision.task_suitability": 1, "decision.unknown_requirements": 1, "decision.revision_id": 1})
            if benchmark and (benchmark.get("decision") or {}).get("revision_id"):
                function["finding_status"] = recommendation_status(benchmark)
                function["current_decision_reference"] = function["benchmark_run_id"] + "/" + benchmark["decision"]["revision_id"]
    return {"analyses": rows}


@router.post("/pr-intelligence/{run_id}/advisory")
async def retry_pr_advisory(run_id: str, user: dict = Depends(engineering_user)):
    record = await col("code_quality_runs").find_one({"run_id": run_id, "kind": "pr_algorithm_intelligence",
        "organization_id": user.get("org_id")}, {"_id": 0})
    if not record:
        raise HTTPException(status_code=404, detail="PR analysis not found")
    await project_access(user, record["project_id"])
    if record.get("authority_review_required") or record["status"] not in {"completed", "insufficient_evidence", "unsupported", "failed"} or not record.get("functions"):
        raise HTTPException(status_code=409, detail="Deterministic analysis is unavailable")
    from domain.services.github_api_service import GitHubAPIService
    from domain.services.pr_algorithm_intelligence_service import PRAlgorithmIntelligenceService
    from agents.algorithm_agent import generate
    workflow = PRAlgorithmIntelligenceService(GitHubAPIService())
    async def current():
        pr = await col("pull_requests").find_one({"id": record["pr_id"], "project_id": record["project_id"],
            "head_sha": record["head_sha"], "algorithm_intelligence_run_id": run_id, "status": "open"})
        return bool(pr) and await workflow.fresh(record)
    try:
        if not await current():
            raise HTTPException(status_code=409, detail="Analysis is historical or superseded")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail="Current PR revision could not be verified")
    return await generate(col("code_quality_runs"), record, "pr", freshness=current)


@router.post("/pr-intelligence/{run_id}/functions/{function_id}/explanation")
async def explain_pr_function(run_id: str, function_id: str, user: dict = Depends(engineering_user)):
    record = await reviewed_record(col("code_quality_runs"), {"run_id": run_id, "kind": "pr_algorithm_intelligence"},
                                   user, "PR analysis not found")
    row = next((item for item in record.get("functions", [])
                if item.get("current", {}).get("function_id") == function_id), None)
    if row is None or (row.get("static") or {}).get("status") != "analyzed":
        raise HTTPException(status_code=404, detail="Function static evidence not found")
    return await service.explain_static_function(run_id, row)


def discovery_view(run):
    """Project a function-discovery run onto the advisory evidence shape; source never leaves the store."""
    return {"run_id": run["run_id"], "project_id": run["repository_id"], "status": run["status"],
            "head_sha": run.get("commit_sha"), "algorithm_advisory": run.get("algorithm_advisory"),
            "functions": [{"current": {"function_id": fn.get("function_id")}, "static_status": "analyzed",
                           "complexity": (fn.get("structure") or {}).get("semantic_cost") or {},
                           "static": {"patterns": [p.get("kind") for p in fn.get("detected_patterns") or []]}}
                          for fn in (run.get("function_discovery") or {}).get("functions", [])]}


@router.post("/discovery/{run_id}/advisory")
async def discovery_advisory(run_id: str, user: dict = Depends(engineering_user)):
    if not user.get("org_id"):
        raise HTTPException(status_code=403, detail="Organization identity required")
    run = await col("code_quality_runs").find_one({"run_id": run_id, "org_id": user.get("org_id"),
                                                   "analysis_level": "purpose_discovery"}, {"_id": 0})
    if not run or not run.get("repository_id"):
        raise HTTPException(status_code=404, detail="Discovery run not found")
    await project_access(user, run["repository_id"])
    view = discovery_view(run)
    if run["status"] != "completed" or not view["functions"]:
        raise HTTPException(status_code=409, detail="Function discovery has not produced functions")
    from agents.algorithm_agent import generate
    return await generate(col("code_quality_runs"), view, "discovery")


def function_slice(text, fn):
    """The function's own lines, dedented; the hash proves they are the analysed revision."""
    import hashlib, textwrap
    if hashlib.sha256(text.encode()).hexdigest() != fn.get("source_hash"):
        raise HTTPException(status_code=409, detail="Repository source no longer matches the analysed revision")
    lines = text.splitlines()
    start, end = fn.get("line") or 0, fn.get("end_line") or 0
    if not 1 <= start <= end <= len(lines):
        raise HTTPException(status_code=409, detail="Recorded function lines are outside the file")
    return textwrap.dedent("\n".join(lines[start - 1:end])) + "\n"


@router.get("/functions/source")
async def function_source(run_id: str = Query(..., max_length=128), function_id: str = Query(..., max_length=64),
                          user: dict = Depends(engineering_user)):
    """Source of one discovered top-level function at its analysed commit, for pre-filling experiments."""
    if not user.get("org_id"):
        raise HTTPException(status_code=403, detail="Organization identity required")
    run = await col("code_quality_runs").find_one({"run_id": run_id, "org_id": user["org_id"],
        "function_discovery.functions.function_id": function_id}, {"_id": 0, "repository_id": 1, "commit_sha": 1,
        "function_discovery.source_revision": 1, "function_discovery.functions.$": 1})
    if not run or not run.get("repository_id"):
        raise HTTPException(status_code=404, detail="Function not found")
    await project_access(user, run["repository_id"])
    fn = run["function_discovery"]["functions"][0]
    if "." in (fn.get("qualified_name") or "") or fn.get("language") not in ("python", "javascript", "typescript"):
        raise HTTPException(status_code=422, detail="Only top-level Python or JavaScript functions can be benchmarked")
    revision = fn.get("source_revision") or run["function_discovery"].get("source_revision") or run.get("commit_sha")
    import base64
    from domain.services.ai_evidence_service import _repository
    from domain.services.github_api_service import GitHubAPIService
    owner, repo = await _repository(run["repository_id"], user["org_id"])
    try:
        data = await GitHubAPIService().client.get_file(owner, repo, fn["path"], ref=revision)
        text = base64.b64decode("".join((data or {}).get("content", "").split()), validate=True).decode("utf-8-sig")
    except Exception as error:
        raise HTTPException(status_code=502, detail="Could not read the function source from GitHub") from error
    return {"project_id": run["repository_id"], "repository": f"{owner}/{repo}", "path": fn["path"],
            "revision": revision, "name": fn.get("name"), "qualified_name": fn.get("qualified_name"),
            "language": fn.get("language"), "line": fn.get("line"), "end_line": fn.get("end_line"),
            **candidate_source(text, fn)}


def python_candidate(text, name):
    """The function plus the same-file helpers, classes, constants and absolute imports it uses.

    Annotations become lazy so a signature naming a type that cannot be imported still defines.
    Relative imports cannot resolve in the single-file sandbox and are reported instead.
    """
    import ast
    tree = ast.parse(text)
    lines = text.splitlines()
    defs, imports = {}, []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defs[node.name] = node
        elif isinstance(node, ast.Assign):
            defs.update({t.id: node for t in node.targets if isinstance(t, ast.Name)})
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            defs[node.target.id] = node
        elif isinstance(node, (ast.Import, ast.ImportFrom)) and getattr(node, "module", None) != "__future__":
            imports.append(node)
    target = defs.get(name)
    if not isinstance(target, (ast.FunctionDef, ast.AsyncFunctionDef)):
        raise HTTPException(status_code=422, detail="The function is not defined at module level")
    keep, queue = {id(target): target}, [target]
    while queue:
        for used in {n.id for n in ast.walk(queue.pop()) if isinstance(n, ast.Name)}:
            node = defs.get(used)
            if node is not None and id(node) not in keep:
                keep[id(node)] = node
                queue.append(node)
    used = {n.id for node in keep.values() for n in ast.walk(node) if isinstance(n, ast.Name)}
    bound = lambda node: {(a.asname or a.name).split(".")[0] for a in node.names}
    needed = [node for node in imports if bound(node) & used]
    segment = lambda node: "\n".join(lines[min([d.lineno for d in getattr(node, "decorator_list", [])] + [node.lineno]) - 1:node.end_lineno])
    omitted = [segment(node) for node in needed if isinstance(node, ast.ImportFrom) and node.level]
    parts = ["from __future__ import annotations",
             *(segment(node) for node in needed if not (isinstance(node, ast.ImportFrom) and node.level)),
             *(segment(node) for node in sorted(keep.values(), key=lambda n: n.lineno))]
    return "\n\n".join(parts) + "\n", omitted


def candidate_source(text, fn):
    function_slice(text, fn)  # proves the file is the analysed revision before anything is built from it
    if fn.get("language") == "python":
        try:
            source, omitted = python_candidate(text, fn["name"])
            return {"source": source, "omitted_imports": omitted}
        except SyntaxError:
            pass
    # shortcut: JS/TS gets only the function's own lines; bundle same-file helpers when a JS parser is available here
    return {"source": function_slice(text, fn), "omitted_imports": []}
