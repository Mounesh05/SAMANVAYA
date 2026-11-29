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


CRASH_AFTER_CODE = '''
import asyncio, os, sys
from motor.motor_asyncio import AsyncIOMotorClient
from domain.models.pr_multi_agent import AgentOutcome, ClaimDraft
from repositories.pr_workflow_repository import PRWorkflowRepository

async def main():
    client = AsyncIOMotorClient(sys.argv[1], serverSelectionTimeoutMS=3000)
    repo = PRWorkflowRepository(client[sys.argv[2]][sys.argv[3]])
    lease = await repo.claim(sys.argv[4], "separate-process")
    row = await repo.read_owned(lease)
    fact = next(item for item in row["snapshot"]["observations"] if item["metric"] == "function_count")
    claim = ClaimDraft(kind="OBSERVATION", statement="Controlled observation", topic="function_count",
        evidence_refs=(fact["evidence_id"],), observation_id=fact["observation_id"], asserted_value=fact["value"])
    await repo.append_step(lease, AgentOutcome(specialist="code_analysis", status="SUCCEEDED",
        summary="Controlled subprocess result", claims=(claim,)), advances=True)
    os._exit(23)

asyncio.run(main())
'''


async def test_real_mongo_abrupt_process_exit_after_step_resumes_without_rerunning_code(real):
    db, manual, calls, repo, service, _ = real
    await add_qa(db)
    job = await start(service)
    process = await asyncio.create_subprocess_exec(sys.executable, "-c", CRASH_AFTER_CODE, os.environ["MONGO_URI"],
        repo.collection.database.name, repo.collection.name, job["job_id"],
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 30)
        assert process.returncode == 23, (stdout.decode(), stderr.decode())
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    partial = await repo.collection.find_one({"_id": job["job_id"]})
    assert partial["status"] == "RUNNING" and "report" not in partial and len(partial["step_results"]) == 1
    await expire(repo, job["job_id"])
    restarted = DurablePRWorkflowService(manual=manual, repository=PRWorkflowRepository(repo.collection))
    await restarted.run_ready()
    final = await restarted.get(job["job_id"], {"employee_id": "A"})
    assert final["status"] == "FINALIZED" and final["generation"] == 2
    assert [view.specialist for view in calls] == ["qa_analysis"]
    assert len(final["step_results"]) == 2 and final["report"]["durable"] is True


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
async def test_actual_ollama_durable_graph_all_five(real, monkeypatch):
    from time import perf_counter
    from unittest.mock import AsyncMock

    from agents.pr_multi_agent import code_specialist, qa_specialist
    from api.routes import releases as release_routes
    from core.config import settings
    from domain.services import release_management
    from test_pr_workflow_durability import seed_algorithm_evidence

    db, manual, _, _, service, _ = real
    manual.model_name = os.environ["SAMANVAYA_PR_LIVE_MODEL"]
    monkeypatch.setattr(settings, "OLLAMA_MODEL", manual.model_name)
    monkeypatch.setattr(settings, "RELEASE_MANAGEMENT_ENABLED", True)
    manual.code_specialist = code_specialist
    manual.qa_specialist = qa_specialist
    request = workflow_tests.ManualPRRequest(project_id="P1", pr_number=7)
    manual.resolver.api.client.get_pull_request.return_value["state"] = "open"
    scope = (await manual.resolver.resolve({"employee_id": "A"}, request)).scope
    await seed_algorithm_evidence(db, scope, "O1")
    assert await manual.resolver.algorithm_facts(scope)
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
        "code_analysis", "algorithm_analysis", "qa_analysis", "cicd_analysis", "devops_analysis"]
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
