"""MAS-13: approval-gated attachment of a finalized advisory report to a release candidate."""

import os
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from motor.motor_asyncio import AsyncIOMotorClient

import test_pr_workflow_durability as durability
from approval_helpers import approve, reject
from domain.services import pr_report_release_attachment as gate
from domain.services.hitl_workflow_service import hitl_service
from domain.services.pr_workflow_durable import DurablePRWorkflowService
from repositories.pr_workflow_repository import PRWorkflowRepository
from test_pr_multi_agent import HEAD, add_qa
from test_pr_workflow_durability import durable  # noqa: F401 - fixture
from test_pr_multi_agent import setup  # noqa: F401 - fixture

pytestmark = pytest.mark.anyio
LEAD = {"employee_id": "A", "role": "LEAD", "org_id": "O1", "project_ids": ["P1"], "is_active": True}
DEVOPS = {"employee_id": "D1", "role": "DEVOPS", "org_id": "O1", "project_ids": ["P1"], "is_active": True}
QA = {"employee_id": "Q1", "role": "QA", "org_id": "O1", "project_ids": ["P1"], "is_active": True}


@pytest.fixture
async def ready(durable, monkeypatch):  # noqa: F811
    from core.config import settings
    db, _, _, _, _, repo, service = durable
    from core import authorization
    from repositories.project_repository import ProjectRepository
    monkeypatch.setattr(settings, "RELEASE_MANAGEMENT_ENABLED", True)
    monkeypatch.setattr(authorization, "_project_repo", ProjectRepository())  # bind to the patched test db
    monkeypatch.setattr(hitl_service, "collection", db["approvals"])
    monkeypatch.setattr(hitl_service.notification_service, "notify", AsyncMock())
    await db.users.insert_many([dict(DEVOPS), dict(QA)])
    await db.release_candidates.insert_one({"_id": "RL1", "organization_id": "O1", "project_id": "P1"})
    await revise(db, 1)
    await add_qa(db)
    job = await durability.start(service)
    await service.execute(job["job_id"])
    assert (await service.get(job["job_id"], {"employee_id": "A"}))["status"] == "FINALIZED"
    return db, service, job["job_id"]


async def revise(db, version, head=HEAD):
    await db.release_revisions.insert_one({"release_id": "RL1", "version": version, "superseded": False,
        "manifest_digest": str(version) * 64, "manifest": {"repository": "owner/repo",
                                                          "pull_requests": [{"number": 7, "head_sha": head}]}})


async def requested(db, service, job_id):
    pending = await gate.request_attachment(service, job_id, "RL1", LEAD)
    return pending, await db.approvals.find_one({"id": pending["approval_id"]}, {"_id": 0})


async def status(call, code):
    with pytest.raises(HTTPException) as error:
        await call
    assert error.value.status_code == code
    return error.value


async def test_approved_report_attaches_once_bound_to_exact_identity(ready):
    db, service, job_id = ready
    pending, approval = await requested(db, service, job_id)
    assert pending["state"] == gate.PENDING and approval["kind"] == gate.KIND
    assert sorted(approval["approvers"]) == ["D1", "Q1"] and approval["requested_by"] == "A"
    binding = pending["binding"]
    row = await service.get(job_id, {"employee_id": "A"})
    assert (binding["job_id"], binding["report_sha256"], binding["snapshot_id"]) == (
        job_id, row["report_sha256"], row["snapshot_id"])
    assert (binding["release_id"], binding["release_version"], binding["manifest_digest"]) == ("RL1", 1, "1" * 64)
    # Replaying the request returns the same paused record and approval.
    assert (await gate.request_attachment(service, job_id, "RL1", LEAD))["approval_id"] == pending["approval_id"]
    assert await db.approvals.count_documents({}) == 1
    assert await gate.for_release("RL1", {"version": 1, "manifest_digest": "1" * 64}) == []

    approved = await approve(approval["id"], DEVOPS)
    assert approved["state"] == gate.APPROVED  # paused until the worker resumes it
    await gate.resume_ready(service)
    await gate.resume_ready(service)
    done = await db.pr_report_release_attachments.find_one({"_id": pending["attachment_id"]})
    assert done["state"] == gate.ATTACHED and done["approved_by"] == "D1"
    attached, = await gate.for_release("RL1", {"version": 1, "manifest_digest": "1" * 64})
    assert attached["authority"] == "ADVISORY_ONLY" and attached["is_current"]
    await status(approve(approval["id"], QA), 400)  # replayed decision
    assert (await db.pr_report_release_attachments.find_one({"_id": pending["attachment_id"]}))["attached_at"] == done["attached_at"]


async def test_requester_and_ineligible_users_cannot_approve(ready):
    db, service, job_id = ready
    _, approval = await requested(db, service, job_id)
    await status(approve(approval["id"], LEAD), 403)
    assert "D1" not in await gate.eligible_approvers("P1", "O1", "D1")
    await db.users.update_one({"employee_id": "Q1"}, {"$set": {"project_ids": []}})
    await status(approve(approval["id"], QA), 403)
    assert (await db.pr_report_release_attachments.find_one({}))["state"] == gate.PENDING


async def test_rejection_and_expiry_never_attach(ready):
    db, service, job_id = ready
    pending, approval = await requested(db, service, job_id)
    await reject(approval["id"], DEVOPS)
    assert (await db.pr_report_release_attachments.find_one({}))["state"] == gate.REJECTED
    await status(approve(approval["id"], QA), 400)

    await revise(db, 2)
    pending, approval = await requested(db, service, job_id)
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    await db.approvals.update_one({"id": approval["id"]}, {"$set": {"expires_at": past}})
    await status(approve(approval["id"], DEVOPS), 400)
    await gate.resume_ready(service)
    assert (await db.pr_report_release_attachments.find_one({"_id": pending["attachment_id"]}))["state"] == gate.EXPIRED
    assert await gate.for_release("RL1", {"version": 2, "manifest_digest": "2" * 64}) == []


@pytest.mark.parametrize("change", ["release_revised", "approver_revoked"])
async def test_stale_or_revoked_approval_is_not_attached(ready, change):
    db, service, job_id = ready
    pending, approval = await requested(db, service, job_id)
    await approve(approval["id"], DEVOPS)
    if change == "release_revised":
        await revise(db, 2)
    else:
        await db.users.update_one({"employee_id": "D1"}, {"$set": {"is_active": False}})
    await gate.resume_ready(service)
    done = await db.pr_report_release_attachments.find_one({"_id": pending["attachment_id"]})
    assert done["state"] == gate.STALE
    assert done["reason"] == {"release_revised": "RELEASE_CHANGED", "approver_revoked": "APPROVER_AUTHORITY_REVOKED"}[change]
    assert (await db.approvals.find_one({"id": approval["id"]}))["status"] == "failed"
    assert await db.pr_report_release_attachments.count_documents({"state": gate.ATTACHED}) == 0


async def test_unrelated_release_or_unfinished_job_cannot_request(ready):
    db, service, job_id = ready
    await db.release_candidates.insert_one({"_id": "RL2", "organization_id": "O1", "project_id": "P1"})
    await db.release_revisions.insert_one({"release_id": "RL2", "version": 1, "superseded": False,
        "manifest_digest": "9" * 64, "manifest": {"repository": "owner/repo",
                                                  "pull_requests": [{"number": 7, "head_sha": "f" * 40}]}})
    await status(gate.request_attachment(service, job_id, "RL2", LEAD), 409)
    assert await db.approvals.count_documents({}) == 0


async def test_unfinished_job_cannot_request(durable, monkeypatch):  # noqa: F811
    db, _, _, _, _, _, service = durable
    monkeypatch.setattr(hitl_service, "collection", db["approvals"])
    await add_qa(db)
    job = await durability.start(service)
    error = await status(gate.request_attachment(service, job["job_id"], "RL1", LEAD), 409)
    assert error.detail["code"] == "REPORT_NOT_FINAL"
    assert await db.approvals.count_documents({}) == 0


@pytest.mark.skipif(os.getenv("SAMANVAYA_MONGO_TESTS") != "1", reason="Opt-in real MongoDB recovery")
async def test_real_mongo_restart_resumes_approved_attachment_exactly_once(ready, monkeypatch):
    db, service, job_id = ready
    client = AsyncIOMotorClient(os.environ["MONGO_URI"], serverSelectionTimeoutMS=3000)
    collection = client["samanvaya_test"]["test_release_attachment_" + os.urandom(8).hex()]
    monkeypatch.setattr(gate, "attachments", lambda: collection)
    try:
        pending, approval = await requested(db, service, job_id)
        await approve(approval["id"], DEVOPS)  # the process stops here, before any worker resumes it
        restarted = DurablePRWorkflowService(manual=service.manual, repository=PRWorkflowRepository(service.repository.collection))
        await gate.resume_ready(restarted)
        first = await collection.find_one({"_id": pending["attachment_id"]})
        await gate.resume_ready(restarted)
        assert first["state"] == gate.ATTACHED
        assert await collection.find_one({"_id": pending["attachment_id"]}) == first
        assert await collection.count_documents({}) == 1
    finally:
        await collection.drop()
        client.close()


async def test_crash_between_claim_and_state_move_is_repaired_on_resume(ready):
    db, service, job_id = ready
    pending, approval = await requested(db, service, job_id)
    assert await hitl_service.claim(approval["id"], "D1")  # approved, then the process dies
    assert (await db.pr_report_release_attachments.find_one({}))["state"] == gate.PENDING
    await gate.resume_ready(service)
    done = await db.pr_report_release_attachments.find_one({"_id": pending["attachment_id"]})
    assert done["state"] == gate.ATTACHED and done["approved_by"] == "D1"


async def test_eligible_approvers_are_not_capped(ready):
    db, _, _ = ready
    await db.users.insert_many([{**DEVOPS, "employee_id": f"D{i}"} for i in range(2, 503)])
    assert len(await gate.eligible_approvers("P1", "O1", "A")) == 503
