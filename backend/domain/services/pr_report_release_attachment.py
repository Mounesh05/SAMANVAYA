"""MAS-13: approval-gated attachment of a Phase 3 advisory report to a release candidate.

Attaching a finalized advisory report as release evidence is the only approval-gated
Phase 3 action. The request pauses in a durable record until a project-scoped Release
Approver (a current release manager or QA verifier for the project, never the requester)
approves it through the existing approvals service. Approval binds to the exact project,
release revision and manifest, job, report digest and evidence snapshot. On approval the
record resumes once: it is re-checked and attached, or marked stale. Rejection, expiry
and staleness never attach. The report stays advisory; release authorization and
deployment approval are unchanged.

States: PENDING_APPROVAL -> APPROVED -> ATTACHED | STALE; PENDING_APPROVAL -> REJECTED | EXPIRED.
Every transition is a compare-and-swap on the current state, so a replay or a second
worker cannot apply it twice.
"""
from datetime import datetime, timezone

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from core.authorization import get_accessible_project_ids
from core.database import col
from domain.models.performance_evidence import canonical_digest
from domain.services import release_management as releases
from domain.services.hitl_workflow_service import ApprovalPriority, hitl_service

KIND = "pr_report_release_attachment"
PENDING, APPROVED, ATTACHED = "PENDING_APPROVAL", "APPROVED", "ATTACHED"
REJECTED, EXPIRED, STALE = "REJECTED", "EXPIRED", "STALE"


def attachments():
    return col("pr_report_release_attachments")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _error(code, message, status=409):
    return HTTPException(status, {"code": code, "message": message}, headers={"Cache-Control": "no-store"})


async def eligible_approvers(project, org, requester):
    """Release Approvers: active, same-org release managers or QA verifiers with project access."""
    eligible = []
    async for user in col("users").find({"org_id": org, "is_active": True, "role": {"$in": ["DEVOPS", "QA"]}},
                                        {"_id": 0}):
        if (user.get("employee_id") and user["employee_id"] != requester
                and (releases.can_manage(user) or releases.can_verify(user))
                and project in await get_accessible_project_ids(user)):
            eligible.append(user["employee_id"])
    return eligible


def _relevant(scope, manifest):
    return (manifest.get("repository", "").casefold() == scope["repository"].casefold() and any(
        pr.get("number") == scope["pr_number"] and pr.get("head_sha") == scope["head_sha"]
        for pr in manifest.get("pull_requests") or ()))


async def request_attachment(service, job_id, release_id, user):
    """Pause attachment of this job's report to the release until a Release Approver decides."""
    row = await service.get(job_id, user)  # current read authorization for the job
    if row.get("status") != "FINALIZED" or not row.get("report"):
        raise _error("REPORT_NOT_FINAL", "Only a finalized advisory report can be attached.")
    if await service.report_currentness(row) != "CURRENT":
        raise _error("REPORT_NOT_CURRENT", "A historical or stale advisory report cannot be attached.")
    scope = row["scope"]
    project, org = scope["project_id"], scope["organization_id"]
    if await releases.authorize(project, user) != org:
        raise _error("RELEASE_ACCESS_DENIED", "Project access required.", 403)
    _, revision = await releases.candidate(project, org, release_id)
    if revision["superseded"] or not _relevant(scope, revision["manifest"]):
        raise _error("RELEASE_NOT_RELEVANT", "The release does not include this pull request head.")
    binding = {"project_id": project, "organization_id": org, "release_id": release_id,
               "release_version": revision["version"], "manifest_digest": revision["manifest_digest"],
               "job_id": job_id, "report_sha256": row["report_sha256"], "snapshot_id": row["snapshot_id"],
               "repository": scope["repository"], "pr_number": scope["pr_number"], "head_sha": scope["head_sha"]}
    requester = user["employee_id"]
    approvers = await eligible_approvers(project, org, requester)
    if not approvers:
        raise _error("NO_ELIGIBLE_APPROVER", "No Release Approver other than the requester is available.")
    key = canonical_digest(binding)
    try:
        await attachments().insert_one({"_id": key, "binding": binding, "state": PENDING, "approval_id": None,
                                        "requested_by": requester, "requested_at": _now()})
    except DuplicateKeyError:
        pass  # Same exact identity: replay returns the existing request.
    doc = await attachments().find_one({"_id": key})
    if doc["state"] == PENDING and not doc["approval_id"]:
        approval = await hitl_service.request_approval(
            action=KIND, description=f"Attach advisory report {binding['report_sha256'][:12]} to release "
                                     f"{release_id} v{binding['release_version']}",
            agent_name="pr-multi-agent", context={"binding": binding}, impact_level="medium",
            priority=ApprovalPriority.NORMAL, approvers=approvers, requested_by=doc["requested_by"],
            kind=KIND, change={"attachment_id": key})
        won = await attachments().update_one({"_id": key, "state": PENDING, "approval_id": None},
                                             {"$set": {"approval_id": approval.id}})
        if won.matched_count != 1:  # a concurrent request linked its approval first
            await hitl_service.mark_failed(approval.id, "Duplicate attachment request")
        doc = await attachments().find_one({"_id": key})
    return view(doc)


def view(doc):
    return {"attachment_id": doc["_id"], **{k: v for k, v in doc.items() if k != "_id"}}


async def approve(approval, user, comment=None):
    """A Release Approver approves; the PR workflow worker then resumes the attachment once (resume_ready)."""
    doc = await attachments().find_one({"_id": approval["change"]["attachment_id"]})
    if not doc or doc["approval_id"] != approval["id"]:
        raise _error("ATTACHMENT_UNAVAILABLE", "The attachment request is unavailable.")
    binding, approver = doc["binding"], user["employee_id"]
    if approver not in await eligible_approvers(binding["project_id"], binding["organization_id"], doc["requested_by"]):
        raise _error("APPROVER_NOT_ELIGIBLE", "You are not a Release Approver for this project.", 403)
    if not await hitl_service.claim(approval["id"], approver, comment):
        raise _error("APPROVAL_NOT_ACTIONABLE", "It has expired, was already decided, or you raised it.", 400)
    moved = await attachments().update_one({"_id": doc["_id"], "state": PENDING, "approval_id": approval["id"]},
                                           {"$set": {"state": APPROVED, "approved_by": approver, "approved_at": _now()}})
    if moved.matched_count != 1:
        await hitl_service.mark_failed(approval["id"], "Attachment request was no longer pending")
        raise _error("ATTACHMENT_NOT_PENDING", "The attachment request was no longer pending.")
    return view(await attachments().find_one({"_id": doc["_id"]}))


async def reject(approval_id):
    """Record a rejection already accepted by the approvals service; never attaches."""
    approval = await hitl_service.get_approval_status(approval_id)
    if approval and approval.get("kind") == KIND and approval.get("status") == "rejected":
        await attachments().update_one({"_id": approval["change"]["attachment_id"], "state": PENDING,
                                        "approval_id": approval_id},
                                       {"$set": {"state": REJECTED, "decided_at": _now(),
                                                 "reason": approval.get("rejection_reason")}})


async def _stale_reason(service, doc):
    binding = doc["binding"]
    row = await service.repository.collection.find_one({"_id": binding["job_id"]})
    if (not row or row.get("status") != "FINALIZED" or row.get("report_sha256") != binding["report_sha256"]
            or row.get("snapshot_id") != binding["snapshot_id"]):
        return "REPORT_CHANGED"
    try:
        service.repository.validate(row)
        if await service.report_currentness(row) != "CURRENT":
            return "REPORT_NOT_CURRENT"
    except HTTPException:
        return "REQUESTER_AUTHORITY_REVOKED"
    revision = await releases.latest(binding["release_id"])
    if (not revision or revision["version"] != binding["release_version"] or revision["superseded"]
            or revision["manifest_digest"] != binding["manifest_digest"]):
        return "RELEASE_CHANGED"
    if doc["approved_by"] not in await eligible_approvers(binding["project_id"], binding["organization_id"],
                                                          doc["requested_by"]):
        return "APPROVER_AUTHORITY_REVOKED"
    return None


async def finish(service, key):
    """Resume an approved attachment exactly once: attach if still current, else mark stale."""
    doc = await attachments().find_one({"_id": key, "state": APPROVED})
    if doc:
        reason = await _stale_reason(service, doc)
        update = ({"state": STALE, "reason": reason, "decided_at": _now()} if reason
                  else {"state": ATTACHED, "attached_at": _now()})
        moved = await attachments().update_one({"_id": key, "state": APPROVED}, {"$set": update})
        if moved.matched_count == 1 and reason:
            await hitl_service.mark_failed(doc["approval_id"], reason)
    return view(await attachments().find_one({"_id": key}))


async def resume_ready(service, limit=20):
    """Restart recovery: finish approved attachments and settle expired or rejected requests."""
    for doc in await attachments().find({"state": APPROVED}, {"_id": 1}).limit(limit).to_list(limit):
        await finish(service, doc["_id"])
    pending = await attachments().find({"state": PENDING, "approval_id": {"$ne": None}}).limit(limit).to_list(limit)
    for doc in pending:
        approval = await hitl_service.get_approval_status(doc["approval_id"])
        if not approval:
            continue
        if approval["status"] == "approved":
            # Crash between hitl claim and the state move: the decision stands, so finish it now.
            moved = await attachments().update_one(
                {"_id": doc["_id"], "state": PENDING, "approval_id": approval["id"]},
                {"$set": {"state": APPROVED, "approved_by": approval.get("approved_by"),
                          "approved_at": approval.get("approved_at") or _now()}})
            if moved.matched_count == 1:
                await finish(service, doc["_id"])
        elif approval["status"] == "rejected":
            await reject(approval["id"])
        elif approval["status"] == "expired" or (approval["status"] == "pending" and approval["expires_at"] <= _now()):
            await attachments().update_one({"_id": doc["_id"], "state": PENDING, "approval_id": approval["id"]},
                                           {"$set": {"state": EXPIRED, "decided_at": _now()}})


async def for_release(release_id, revision):
    """Attached advisory reports for a release; advisory only, never a gate input."""
    rows = await attachments().find({"binding.release_id": release_id, "state": ATTACHED}).limit(50).to_list(50)
    return [{"attachment_id": row["_id"], "job_id": row["binding"]["job_id"],
             "report_sha256": row["binding"]["report_sha256"], "approved_by": row["approved_by"],
             "attached_at": row["attached_at"], "authority": "ADVISORY_ONLY",
             "is_current": row["binding"]["release_version"] == revision["version"]
             and row["binding"]["manifest_digest"] == revision["manifest_digest"]} for row in rows]
