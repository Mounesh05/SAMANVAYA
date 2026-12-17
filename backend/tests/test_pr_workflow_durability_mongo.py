"""Opt-in real Mongo server-clock, concurrency and abrupt-process recovery checks."""

import asyncio
import os
import sys
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from motor.motor_asyncio import AsyncIOMotorClient

import test_pr_multi_agent as workflow_tests
from test_pr_multi_agent import add_qa
from domain.services.pr_workflow_durable import DurablePRWorkflowService
from repositories.pr_workflow_repository import PRWorkflowRepository, LeaseLost

setup = workflow_tests.setup
pytestmark = [pytest.mark.anyio, pytest.mark.skipif(os.getenv("SAMANVAYA_MONGO_TESTS") != "1",
                                                  reason="Opt-in real MongoDB durability tests")]


@pytest.fixture
async def real(setup):
    db, _, manual, calls = setup
    client = AsyncIOMotorClient(os.environ["MONGO_URI"], serverSelectionTimeoutMS=3000)
    name = "test_pr_workflow_" + uuid4().hex
    collection = client["samanvaya_test"][name]
    try:
        await client.admin.command("ping")
        repo = PRWorkflowRepository(collection)
        service = DurablePRWorkflowService(manual=manual, repository=repo)
        yield db, manual, calls, repo, service, client
    finally:
        assert collection.name == name and name.startswith("test_pr_workflow_")
        await collection.drop()
        client.close()


async def start(service):
    return await service.start({"project_id": "P1", "pr_number": 7}, {"employee_id": "A"})


async def expire(repo, job_id):
    # Deliberate failure injection in this test's exclusively owned temporary collection.
    await repo.collection.update_one({"_id": job_id}, {"$set": {
        "lease_expires_at": datetime.now(timezone.utc) - timedelta(seconds=5)}})


async def test_real_mongo_duplicate_starts_atomic_claims_server_time_and_fencing(real):
    _, _, _, repo, service, client = real
    jobs = await asyncio.gather(*(start(service) for _ in range(12)))
    key = jobs[0]["job_id"]
    assert len({row["job_id"] for row in jobs}) == 1 and await repo.collection.count_documents({}) == 1
    claims = await asyncio.gather(*(repo.claim(key, str(i)) for i in range(16)))
    lease = next(claim for claim in claims if claim is not None)
    assert sum(claim is not None for claim in claims) == 1 and lease.generation == 1
    before = (await repo.collection.find_one({"_id": key}))["lease_expires_at"]
    assert await repo.renew(lease)
    after = (await repo.collection.find_one({"_id": key}))["lease_expires_at"]
    server_time = (await client.admin.command("hello"))["localTime"]
    assert after >= before and 0 < (after - server_time).total_seconds() <= 91
    await expire(repo, key)
    assert not await repo.renew(lease)
    with pytest.raises(LeaseLost):
        await repo.fail(lease, "LATE", "AFTER_EXPIRY")
    replacement = await repo.claim(key, "replacement")
    assert replacement.generation == 2
    with pytest.raises(LeaseLost):
        await repo.read_owned(lease)


CRASH_DURING_CODE = '''
import asyncio, os, sys
from motor.motor_asyncio import AsyncIOMotorClient
from domain.models.pr_multi_agent import AgentOutcome, ClaimDraft
from repositories.pr_workflow_repository import PRWorkflowRepository

async def main():
    client = AsyncIOMotorClient(sys.argv[1], serverSelectionTimeoutMS=3000)
    repo = PRWorkflowRepository(client[sys.argv[2]][sys.argv[3]])
    lease = await repo.claim(sys.argv[4], "separate-process")
    row = await repo.read_owned(lease)
    if sys.argv[5] == "before":
        os._exit(23)
    fact = next(item for item in row["snapshot"]["observations"] if item["metric"] == "function_count")
    claim = ClaimDraft(kind="OBSERVATION", statement="Controlled observation", topic="function_count",
        evidence_refs=(fact["evidence_id"],), observation_id=fact["observation_id"], asserted_value=fact["value"])
    await repo.append_step(lease, AgentOutcome(specialist="code_analysis", status="SUCCEEDED",
        summary="Controlled subprocess result", claims=(claim,)), advances=True)
    os._exit(23)

asyncio.run(main())
'''


@pytest.mark.parametrize("boundary", ["before", "after"])
async def test_real_mongo_abrupt_process_exit_recovers_from_exact_checkpoint(real, boundary):
    db, manual, calls, repo, service, _ = real
    await add_qa(db)
    job = await start(service)
    process = await asyncio.create_subprocess_exec(sys.executable, "-c", CRASH_DURING_CODE, os.environ["MONGO_URI"],
        repo.collection.database.name, repo.collection.name, job["job_id"], boundary,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 30)
        assert process.returncode == 23, (stdout.decode(), stderr.decode())
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    partial = await repo.collection.find_one({"_id": job["job_id"]})
    assert partial["status"] == "RUNNING" and "report" not in partial
    assert len(partial["step_results"]) == int(boundary == "after")
    await expire(repo, job["job_id"])
    restarted = DurablePRWorkflowService(manual=manual, repository=PRWorkflowRepository(repo.collection))
    await restarted.run_ready()
    final = await restarted.get(job["job_id"], {"employee_id": "A"})
    assert final["status"] == "FINALIZED" and final["generation"] == 2
    expected = ["qa_analysis"] if boundary == "after" else ["code_analysis", "qa_analysis"]
    assert [view.specialist for view in calls] == expected
    assert len(final["step_results"]) == 2 and final["report"]["durable"] is True


CRASH_AT_STAGE = '''
import asyncio, os, sys
from motor.motor_asyncio import AsyncIOMotorClient
from domain.models.pr_multi_agent import AgentOutcome, PRSnapshot
from repositories.pr_workflow_repository import PRWorkflowRepository, parse

async def main():
    uri, database, collection, job_id, target, boundary = sys.argv[1:]
    repo = PRWorkflowRepository(AsyncIOMotorClient(uri, serverSelectionTimeoutMS=3000)[database][collection])
    lease = await repo.claim(job_id, "separate-process")
    stages = parse(PRSnapshot, (await repo.read_owned(lease))["snapshot"]).stages()
    for stage in stages[:stages.index(target) + (boundary == "after")]:
        await repo.append_step(lease, AgentOutcome(specialist=stage, status="SUCCEEDED",
            summary="Controlled subprocess result"), advances=True)
    os._exit(23)

asyncio.run(main())
'''


@pytest.mark.parametrize("boundary", ["before", "after"])
@pytest.mark.parametrize("target", ["security_analysis", "algorithm_analysis", "cicd_analysis", "devops_analysis"])
async def test_real_mongo_process_exit_at_each_optional_stage_recovers_once(real, monkeypatch, target, boundary):
    """MA-21: abrupt worker exit around each optional stage replays only incomplete work and publishes once."""
    import hashlib
    from agents import pr_multi_agent
    from domain.models.pr_multi_agent import OPTIONAL_STAGE_MARKERS, SpecialistReply
    from domain.services.phase2_algorithm_reader import PersistedPhase2Reader
    from test_phase2_algorithm_reader import store

    db, manual, calls, repo, service, _ = real
    # Synthetic Phase 2 rows activate the stage only; this is crash scaffolding, not Phase 2 integration evidence.
    org = lambda rows: rows[0].update(organization_id="O1")
    monkeypatch.setattr(PersistedPhase2Reader.__init__, "__defaults__",
                        (store(code_quality_runs=org, algorithm_function_contracts=org),))
    await db.code_quality_runs.insert_one({
        "run_id": "quality-security-fixture", "repository_id": "P1", "commit_sha": workflow_tests.HEAD,
        "status": "completed", "tools_executed": ["bandit"],
        "execution_provenance": {"method": "quality-snapshot-v1", "organization_id": "O1", "repository": "owner/repo",
                                 "source_hashes": {"module.py": hashlib.sha256(workflow_tests.SOURCE).hexdigest()}},
    })
    await db.code_quality_findings.insert_one({
        "run_id": "quality-security-fixture", "repository_id": "P1", "file_path": "module.py", "line_number": 1,
        "source_tool": "bandit", "rule_id": "B101", "category": "security", "message": "Synthetic security finding"})
    await add_qa(db, organization_id="O1", artifact_provenance={
        "repository": "owner/repo", "commit_sha": workflow_tests.HEAD, "revision_kind": "pr_head",
        "workflow_run_id": 123, "run_attempt": 1, "artifact_id": 456, "artifact_sha256": "c" * 64,
        "workflow_conclusion": "failure", "verification_scope": "GITHUB_ARTIFACT_BYTES_AT_RUN",
    })

    async def release_facts(_scope):
        return "RL-verified/1", {"release_manifest_digest": "d" * 64, "release_review_state": "on_hold"}

    async def cicd(view):
        calls.append(view)
        return workflow_tests.reply(view)

    async def grounded(view):
        calls.append(view)
        marker = OPTIONAL_STAGE_MARKERS[view.specialist]
        fact = next((row for row in view.observations if row.metric == marker), view.observations[0])
        return SpecialistReply.model_validate({"summary": "Observed verified fact", "claims": [{
            "kind": "OBSERVATION", "statement": "Observed fact", "topic": fact.metric,
            "evidence_refs": [fact.evidence_id], "observation_id": fact.observation_id, "asserted_value": fact.value}]})

    monkeypatch.setattr(manual.resolver, "release_facts", release_facts)
    monkeypatch.setattr(pr_multi_agent, "_model_reply", grounded)
    manual.cicd_specialist = cicd
    job = await start(service)
    process = await asyncio.create_subprocess_exec(sys.executable, "-c", CRASH_AT_STAGE, os.environ["MONGO_URI"],
        repo.collection.database.name, repo.collection.name, job["job_id"], target, boundary,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 30)
        assert process.returncode == 23, (stdout.decode(), stderr.decode())
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    stages = ["code_analysis", "security_analysis", "algorithm_analysis", "qa_analysis", "cicd_analysis",
              "devops_analysis"]
    done = stages.index(target) + (boundary == "after")
    partial = await repo.collection.find_one({"_id": job["job_id"]})
    assert partial["status"] == "RUNNING" and "report" not in partial
    assert [step["outcome"]["specialist"] for step in partial["step_results"]] == stages[:done]
    await expire(repo, job["job_id"])
    restarted = DurablePRWorkflowService(manual=manual, repository=PRWorkflowRepository(repo.collection))
    await restarted.run_ready()
    final = await restarted.get(job["job_id"], {"employee_id": "A"})
    assert final["status"] == "FINALIZED" and final["generation"] == 2, final.get("last_error")
    assert [view.specialist for view in calls] == stages[done:]
    assert [step["outcome"]["specialist"] for step in final["step_results"]] == stages
    assert [outcome["specialist"] for outcome in final["report"]["outcomes"]] == stages
    assert await repo.collection.count_documents({"report": {"$exists": True}}) == 1
    await restarted.run_ready()
    assert (await restarted.get(job["job_id"], {"employee_id": "A"}))["report"] == final["report"]


QUOTA_PROCESS = """
import asyncio, json, sys
from types import SimpleNamespace
from fastapi import HTTPException
from motor.motor_asyncio import AsyncIOMotorClient

from core.config import settings
from domain.models.pr_multi_agent import PRScope, PRSnapshot
from domain.services.pr_workflow_durable import DurablePRWorkflowService
from repositories.pr_workflow_repository import PRWorkflowRepository, snapshot_digest

async def main():
    settings.PR_WORKFLOW_MAX_ACTIVE_PER_ACTOR = 2
    settings.PR_WORKFLOW_MAX_ACTIVE_PER_ORG = 3
    settings.PR_WORKFLOW_MAX_ACTIVE_TOTAL = 4
    uri, database, collection, scenario, sequence = sys.argv[1:]
    client = AsyncIOMotorClient(uri, serverSelectionTimeoutMS=3000)
    repo = PRWorkflowRepository(client[database][collection])
    async def authorize(user, request):
        owner = user["employee_id"]
        return {"owner_id": owner, "organization_id": user["fixture_org"]}, "o", "r"
    async def actual_pr(owner, repo_name, number):
        return {"number": number, "head": {"sha": "a" * 40},
                "base": {"sha": "b" * 40, "repo": {"full_name": "o/r"}}}
    async def resolve(user, request):
        scope = PRScope(owner_id=user["employee_id"], organization_id=user["fixture_org"],
                        project_id=request.project_id, repository="o/r", pr_number=request.pr_number,
                        head_sha="a" * 40, base_sha="b" * 40)
        snapshot = PRSnapshot(snapshot_id="0" * 64, scope=scope, references=(), observations=())
        return snapshot.model_copy(update={"snapshot_id": snapshot_digest(snapshot)})
    async def current(snapshot):
        return True
    async def check_snapshot(state):
        return True
    resolver = SimpleNamespace(authorize=authorize, resolve=resolve, workflow_evidence_current=current,
                               api=SimpleNamespace(client=SimpleNamespace(get_pull_request=actual_pr)))
    service = DurablePRWorkflowService(
        manual=SimpleNamespace(check_enabled=lambda: None, resolver=resolver, authorize_snapshot=check_snapshot),
        repository=repo)
    worker = int(sequence)
    await repo.collection.insert_one({"_id": f"barrier-{worker}"})
    async with asyncio.timeout(15):
        while await repo.collection.count_documents({"_id": {"$in": ["barrier-0", "barrier-1"]}}) < 2:
            await asyncio.sleep(0.03)

    def identity(n):
        return {"employee_id": "same" if scenario == "actor" else f"worker-{worker}-{n}",
                "fixture_org": "shared" if scenario != "global" else f"org-{worker}"}
    # Header reauthorization receives only the persisted principal identity.
    actors = {identity(n)["employee_id"]: identity(n) for n in range(3)}
    async def reauthorize(user, request):
        return await authorize(actors[user["employee_id"]], request)
    resolver.authorize = reauthorize
    outcomes = []
    for n in range(3):
        try:
            await service.start({"project_id": "P1", "pr_number": 1 + 3 * worker + n}, identity(n))
            outcomes.append(202)
        except HTTPException as exc:
            outcomes.append(exc.status_code)
    print(json.dumps({"outcomes": outcomes}))
    client.close()

asyncio.run(main())
"""


@pytest.mark.parametrize(("scenario", "limit", "denial"), [("actor", 2, 429), ("org", 3, 429), ("global", 4, 503)])
async def test_real_mongo_admission_quotas_across_processes(real, scenario, limit, denial):
    import json

    _, _, _, repo, _, _ = real
    workers = []
    try:
        for worker in range(2):
            workers.append(await asyncio.create_subprocess_exec(
                sys.executable, "-c", QUOTA_PROCESS, os.environ["MONGO_URI"], repo.collection.database.name,
                repo.collection.name, scenario, str(worker), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE))
        completed = await asyncio.wait_for(asyncio.gather(*(worker.communicate() for worker in workers)), timeout=45)
        outcomes = []
        for worker, (out, err) in zip(workers, completed):
            assert worker.returncode == 0, err.decode()
            outcomes.extend(json.loads(out)["outcomes"])
        assert outcomes.count(202) == limit and outcomes.count(denial) == 6 - limit
        assert (await repo.active_counts("same", "shared"))["total"] == limit
    finally:
        for worker in workers:
            if worker.returncode is None:
                worker.kill()
                await worker.wait()


async def test_real_mongo_competing_workers_publish_one_immutable_report(real):
    db, manual, calls, repo, service, _ = real
    await add_qa(db)
    job = await start(service)
    workers = [DurablePRWorkflowService(manual=manual, repository=PRWorkflowRepository(repo.collection)) for _ in range(8)]
    await asyncio.gather(*(worker.execute(job["job_id"]) for worker in workers))
    final = await service.get(job["job_id"], {"employee_id": "A"})
    assert final["status"] == "FINALIZED" and final["generation"] == 1 and len(calls) == 2
    assert len(final["step_results"]) == 2
    assert await repo.collection.count_documents({"report": {"$exists": True}}) == 1
    report = final["report"]
    await service.run_ready()
    assert (await service.get(job["job_id"], {"employee_id": "A"}))["report"] == report

@pytest.mark.skipif(not os.getenv("SAMANVAYA_PR_LIVE_MODEL"), reason="Opt-in live model with synthetic PR evidence")
async def test_actual_ollama_durable_graph_with_verified_ci(real, monkeypatch):
    import json
    from time import perf_counter
    from agents.pr_multi_agent import code_specialist, qa_specialist
    from core.config import settings

    db, manual, _, _, service, _ = real
    manual.model_name = os.environ["SAMANVAYA_PR_LIVE_MODEL"]
    monkeypatch.setattr(settings, "OLLAMA_MODEL", manual.model_name)
    manual.code_specialist = code_specialist
    manual.qa_specialist = qa_specialist
    await add_qa(db, organization_id="O1", artifact_provenance={
        "repository": "owner/repo", "commit_sha": "a" * 40, "revision_kind": "pr_head",
        "workflow_run_id": 123, "run_attempt": 1, "artifact_id": 456, "artifact_sha256": "c" * 64,
        "workflow_conclusion": "failure", "verification_scope": "GITHUB_ARTIFACT_BYTES_AT_RUN",
    })
    job = await start(service)
    started = perf_counter()
    for _ in range(3):
        await service.execute(job["job_id"])
        row = await service.get(job["job_id"], {"employee_id": "A"})
        if row["status"] != "RETRY_WAIT":
            break
        await asyncio.sleep(2 ** row["attempts"])
    print(json.dumps({"model": manual.model_name, "seconds": round(perf_counter() - started, 2),
                      "status": row["status"], "attempts": row["attempts"], "steps": row["step_results"],
                      "analysis_status": row.get("analysis_status"), "report": row.get("report")}))
    assert row["status"] == "FINALIZED"
    assert row["report"]["collaboration"] == "MULTI_SPECIALIST"
    assert any(claim["specialist"] == "cicd_analysis" and claim["assertion_status"] == "SUPPORTED"
               for claim in row["report"]["claims"])


@pytest.mark.skipif(not os.getenv("SAMANVAYA_PR_LIVE_MODEL"), reason="Opt-in live model with controlled evidence")
async def test_actual_ollama_durable_graph_with_release_evidence(real, monkeypatch):
    from time import perf_counter
    from unittest.mock import AsyncMock

    from agents.pr_multi_agent import code_specialist, qa_specialist
    from api.routes import releases as release_routes
    from core.config import settings
    from domain.services import release_management
    db, manual, _, _, service, _ = real
    manual.model_name = os.environ["SAMANVAYA_PR_LIVE_MODEL"]
    monkeypatch.setattr(settings, "OLLAMA_MODEL", manual.model_name)
    monkeypatch.setattr(settings, "RELEASE_MANAGEMENT_ENABLED", True)
    manual.code_specialist = code_specialist
    manual.qa_specialist = qa_specialist
    request = workflow_tests.ManualPRRequest(project_id="P1", pr_number=7)
    manual.resolver.api.client.get_pull_request.return_value["state"] = "open"
    scope = (await manual.resolver.resolve({"employee_id": "A"}, request)).scope
    await add_qa(db, organization_id="O1", artifact_provenance={
        "repository": "owner/repo", "commit_sha": scope.head_sha, "revision_kind": "pr_head",
        "workflow_run_id": 123, "run_attempt": 1, "artifact_id": 456, "artifact_sha256": "c" * 64,
        "workflow_conclusion": "failure", "verification_scope": "GITHUB_ARTIFACT_BYTES_AT_RUN",
    })
    # Controlled release provider boundary. The mounted release lifecycle proves the approval separately.
    monkeypatch.setattr(release_management, "authorize", AsyncMock(return_value="O1"))
    monkeypatch.setattr(release_management, "environment", AsyncMock(return_value={"active_release": "RL-test"}))
    monkeypatch.setattr(release_routes, "visible_candidate", AsyncMock(return_value=({}, {
        "superseded": False, "manifest": {"project_id": "P1", "organization_id": "O1", "repository": "owner/repo",
            "target_sha": "d" * 40, "pull_requests": [{"number": 7, "head_sha": scope.head_sha}]},
    })))
    monkeypatch.setattr(release_management, "detail", AsyncMock(return_value={
        "id": "RL-test", "version": 1, "manifest_digest": "e" * 64, "evidence_digest": "f" * 64,
        "state": "approved", "deployment": {"status": "unknown"}, "blockers": [],
        "evidence": {"qa": {"status": "passed"}}, "qa_verification": {"is_current": True},
        "release_decision": {"is_current": True},
    }))
    job = await start(service)
    started = perf_counter()
    await service.execute(job["job_id"])
    row = await service.get(job["job_id"], {"employee_id": "A"})
    report = row.get("report") or {}
    print({"model": manual.model_name, "seconds": round(perf_counter() - started, 2),
           "status": row["status"], "attempts": row["attempts"], "analysis_status": row.get("analysis_status"),
           "outcomes": [(item["specialist"], item["status"], item["error_code"]) for item in report.get("outcomes", [])],
           "claims": [(item["specialist"], item["assertion_status"]) for item in report.get("claims", [])]})
    assert row["status"] == "FINALIZED"
    outcomes = row["report"]["outcomes"]
    assert [item["specialist"] for item in outcomes] == [
        "code_analysis", "qa_analysis", "cicd_analysis", "devops_analysis"]
    assert all(item["status"] == "SUCCEEDED" for item in outcomes)
    assert row["report"]["collaboration"] == "MULTI_SPECIALIST"


@pytest.mark.skipif(not os.getenv("SAMANVAYA_PR_LIVE_MODEL"), reason="Opt-in real inference control tests")
@pytest.mark.parametrize("interruption", ["cancel", "revoke"])
async def test_actual_ollama_in_flight_cannot_publish_after_control_change(real, monkeypatch, interruption):
    from agents import llm_provider
    from agents.pr_multi_agent import code_specialist
    from core.config import settings

    db, manual, _, repository, service, _ = real
    model = os.environ["SAMANVAYA_PR_LIVE_MODEL"]
    monkeypatch.setattr(settings, "OLLAMA_MODEL", model)
    manual.model_name = model
    manual.code_specialist = code_specialist
    dispatched = asyncio.Event()
    original = llm_provider.get_ollama_llm

    async def provider_request(request):
        if request.url.path == "/api/generate":
            dispatched.set()

    def instrumented(**kwargs):
        provider = original(**kwargs)
        provider._async_client._client.event_hooks["request"].append(provider_request)
        return provider

    monkeypatch.setattr(llm_provider, "get_ollama_llm", instrumented)
    job = await start(service)
    running = asyncio.create_task(service.execute(job["job_id"]))
    try:
        await asyncio.wait_for(dispatched.wait(), 20)
        assert not running.done()
        if interruption == "cancel":
            await service.cancel(job["job_id"], {"employee_id": "A"})
        else:
            await db.users.update_one({"employee_id": "A"}, {"$set": {"is_active": False}})
        await asyncio.wait_for(running, 130)
    finally:
        if not running.done():
            running.cancel()
            with suppress(asyncio.CancelledError):
                await running
    stored = await repository.collection.find_one({"_id": job["job_id"]})
    assert stored["status"] == ("CANCELLED" if interruption == "cancel" else "FAILED")
    assert not stored.get("report") and not stored["step_results"]
    print(f"{interruption}: {stored['status']} after real Ollama transport dispatch. No committed step or report.")
