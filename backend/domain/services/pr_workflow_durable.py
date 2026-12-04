"""Explicit internal start/read/pump operations. No routes, startup hooks or automatic triggers."""

import asyncio
import re
from uuid import uuid4

import httpx
from fastapi import HTTPException
from pymongo.errors import PyMongoError

from agents.pr_multi_agent_durable import DurablePRGraph, RetryableInference
from core.config import settings
from core.database import col
from domain.models.pr_multi_agent import DURABLE_STAGES, ManualPRRequest, PRScope, PRSnapshot
from domain.services.pr_multi_agent_service import ManualPRWorkflowService
from domain.services.pr_multi_agent_evidence import pr_revisions
from repositories.pr_repository import PRRepository
from repositories.pr_workflow_repository import JOB_VERSION, PRWorkflowRepository, LeaseLost, InvalidWorkflowRecord, parse

HEARTBEAT_SECONDS = 20
# AI-01: reserve bounded time for every applicable specialist and evidence work.
# A finished-but-unsuccessful job is re-run on request instead of handed back.
DEAD = ("FAILED", "CANCELLED")
EXECUTION_SECONDS = max(180, len(DURABLE_STAGES) * settings.PR_AGENT_SPECIALIST_TIMEOUT_SECONDS + 60)


class DurablePRWorkflowService:
    def __init__(self, manual=None, repository=None):
        self.manual = manual if manual is not None else ManualPRWorkflowService()
        self.repository = repository if repository is not None else PRWorkflowRepository()
        self.worker_id = uuid4().hex
        self._slot = asyncio.Lock()
        # v4 MA-19: the quota re-check and the insert happen together, so simultaneous
        # starts cannot all pass the count. Held only for those two fast steps.
        self._admission = asyncio.Lock()

    async def authorize_header(self, header, user, *, allow_disabled=False):
        if not allow_disabled:
            self.manual.check_enabled()
        identity = user.get("employee_id") if isinstance(user, dict) else None
        if header is None or not isinstance(identity, str) or identity != header["scope"].get("owner_id"):
            raise HTTPException(404, "Workflow not available")
        scope, request = parse(PRScope, header["scope"]), parse(ManualPRRequest, header["request"])
        if request.project_id != scope.project_id or request.pr_number != scope.pr_number or request.expected_head_sha != scope.head_sha:
            raise InvalidWorkflowRecord("Stored request conflicts with scope")
        access, owner, repo = await self.manual.resolver.authorize({"employee_id": identity}, request)
        if (access["owner_id"] != scope.owner_id or access["organization_id"] != scope.organization_id
                or owner + "/" + repo != scope.repository):
            raise HTTPException(403, "Workflow scope is no longer authorized")
        return scope, request

    @staticmethod
    def summary(row):
        return {"job_id": row["job_id"], "status": row["status"], "snapshot_id": row["snapshot_id"]}

    async def start(self, request, current_user, *, expected_target=None, check_intake=None):
        self.manual.check_enabled()
        request = request if isinstance(request, ManualPRRequest) else ManualPRRequest.model_validate(request)
        async with asyncio.timeout(75):
            access, owner, repo = await self.manual.resolver.authorize(current_user, request)
            if expected_target and expected_target[0].casefold() != (owner + "/" + repo).casefold():
                raise HTTPException(409, "Webhook repository no longer matches the project")
            pr = await self.manual.resolver.api.client.get_pull_request(owner, repo, request.pr_number)
            head, base = pr_revisions(pr, owner + "/" + repo, request.pr_number)
            if expected_target and expected_target[1] != base:
                raise HTTPException(409, "Webhook PR base changed")
            if request.expected_head_sha is not None and request.expected_head_sha != head:
                raise HTTPException(409, "Requested PR revision changed")
            scope = PRScope(owner_id=access["owner_id"], organization_id=access["organization_id"], project_id=request.project_id,
                            repository=owner + "/" + repo, pr_number=request.pr_number, head_sha=head, base_sha=base)
            key = self.repository.identity(scope)
            refresh = await self.repository.header(key) is not None
            if refresh:
                prior = await self.get(key, current_user)
                if (prior["status"] not in DEAD
                        and await self.manual.resolver.workflow_evidence_current(parse(PRSnapshot, prior["snapshot"]))):
                    return self.summary(prior)
            else:
                await self._enforce_quota(scope)
            pinned = ManualPRRequest(project_id=request.project_id, pr_number=request.pr_number, expected_head_sha=head)
            snapshot = await self.manual.resolver.resolve(current_user, pinned)
            if snapshot.scope != scope:
                raise HTTPException(409, "PR scope changed during job creation")
            await self.manual.authorize_snapshot({"actor_id": scope.owner_id, "request": pinned, "snapshot": snapshot})
            await self.repository.ensure_indexes()
            published_key = None
            async with self._admission:
                if check_intake is not None:
                    check_intake()
                admission = await self.repository.acquire_admission(uuid4().hex)
                if admission is None:
                    raise HTTPException(429, "Another analysis is being prepared. Retry shortly.")
                try:
                    existing = await self.repository.header(key)
                    if existing is not None:
                        if existing["snapshot_id"] == snapshot.snapshot_id:
                            published_key = key
                        else:
                            refresh = True
                    if published_key is None and refresh:
                        key = self.repository.identity(scope, snapshot.snapshot_id)
                        if await self.repository.header(key) is not None:
                            published_key = key
                    if published_key is None:
                        if await self.repository.header(key) is None:
                            await self._enforce_quota(scope)
                        if not await self.repository.owns_admission(admission):
                            raise HTTPException(503, "Analysis admission changed. Retry shortly.")
                        if check_intake is not None:
                            check_intake()
                        published_key = (await self.repository.create(pinned, snapshot, refreshed=True) if refresh
                                         else await self.repository.create(pinned, snapshot))
                    elif (await self.repository.header(published_key))["status"] in DEAD:
                        await self._enforce_quota(scope)
                        if not await self.repository.owns_admission(admission):
                            raise HTTPException(503, "Analysis admission changed. Retry shortly.")
                        if check_intake is not None:
                            check_intake()
                        await self.repository.revive(published_key, snapshot.snapshot_id)
                finally:
                    await self.repository.release_admission(admission)
            return self.summary(await self.get(published_key, current_user))

    async def _enforce_quota(self, scope):
        """AI-02: bounded queue with per-requester and per-organisation limits."""
        counts = await self.repository.active_counts(scope.owner_id, scope.organization_id)
        if counts["actor"] >= settings.PR_WORKFLOW_MAX_ACTIVE_PER_ACTOR:
            raise HTTPException(429, "You already have the maximum number of advisory analyses in progress. "
                                     "Wait for one to finish or cancel it.")
        if counts["organization"] >= settings.PR_WORKFLOW_MAX_ACTIVE_PER_ORG:
            raise HTTPException(429, "Your organisation has the maximum number of advisory analyses in progress. Retry later.")
        if counts["total"] >= settings.PR_WORKFLOW_MAX_ACTIVE_TOTAL:
            raise HTTPException(503, "The advisory analysis queue is full. Retry later.")

    async def cancel(self, key, current_user):
        """AI-02: the requester stops their own queued or running analysis."""
        header = await self.repository.header(key)
        scope, _ = await self.authorize_header(header, current_user, allow_disabled=True)
        if header["status"] not in ("PENDING", "RUNNING", "RETRY_WAIT"):
            raise HTTPException(409, "This analysis has already finished")
        if not await self.repository.cancel(key, scope.owner_id):
            raise HTTPException(409, "This analysis has already finished")
        return await self.get(key, current_user, allow_disabled=True)

    async def get(self, key, current_user, *, allow_disabled=False):
        if not allow_disabled:
            self.manual.check_enabled()
        header = await self.repository.header(key)
        scope, _ = await self.authorize_header(header, current_user, allow_disabled=allow_disabled)
        # Authorization is resolved from current account data before reading any evidence/model fields.
        row = await self.repository.collection.find_one({"_id": key,
            **{"scope." + field: value for field, value in scope.model_dump(mode="json").items()}})
        if row is None:
            raise HTTPException(404, "Workflow not available")
        self.repository.validate(row)
        await self.authorize_header(header, current_user, allow_disabled=allow_disabled)
        return {key: value for key, value in row.items() if key != "_id"}

    async def report_currentness(self, row):
        report = row.get("report")
        if report is None:
            return None
        if report["status"] == "STALE_ADVISORY":
            return "HISTORICAL"
        snapshot = parse(PRSnapshot, row["snapshot"])
        state = {"actor_id": snapshot.scope.owner_id, "request": parse(ManualPRRequest, row["request"]),
                 "snapshot": snapshot}
        current = await self.manual.authorize_snapshot(state, check_revision=True)
        if current:
            current = await self.manual.resolver.workflow_evidence_current(snapshot)
        await self.manual.authorize_snapshot(state)
        return "CURRENT" if current else "HISTORICAL"

    async def lookup_report(self, request, repository, user):
        self.manual.check_enabled()
        access, owner, name = await self.manual.resolver.authorize(user, request)
        linked = f"{owner}/{name}"
        if repository.casefold() != linked.casefold():
            raise HTTPException(409, "The linked repository changed. Refresh the task evidence.")
        project = PRRepository._project_scope([request.project_id], access["organization_id"])
        prs = await col("pull_requests").find({
            **project, "repo_id": {"$regex": "^" + re.escape(linked) + "$", "$options": "i", "$not": {"$type": "array"}},
            "pr_number": {"$eq": request.pr_number, "$not": {"$type": "array"}},
        }, {"head_sha": 1, "base_sha": 1}).limit(2).to_list(2)
        if len(prs) != 1 or prs[0].get("head_sha") != request.expected_head_sha:
            raise HTTPException(409, "The synchronized PR head changed or is ambiguous. Refresh the task evidence.")
        identities = await self.repository.collection.find({
            "schema_version": JOB_VERSION, "scope.owner_id": access["owner_id"],
            "scope.organization_id": access["organization_id"], "scope.project_id": request.project_id,
            "scope.repository": linked, "scope.pr_number": request.pr_number, "scope.head_sha": request.expected_head_sha,
        }, {"_id": 1, "scope.base_sha": 1}).sort("created_at", -1).limit(21).to_list(21)
        if len(identities) > 20:
            raise HTTPException(409, "Too many evidence revisions match this head. Open the intended analysis by ID.")
        if len({item["scope"]["base_sha"] for item in identities}) > 1:
            raise HTTPException(409, "Multiple base revisions match this head. Open the intended analysis by ID.")
        for item in identities:
            # Reuse the private job read, including current permissions and immutable report validation.
            row = await self.get(item["_id"], user)
            report = row.get("report")
            base_sha = prs[0].get("base_sha")
            if (report and report["status"] != "STALE_ADVISORY"
                    and (base_sha is None or row["scope"]["base_sha"] == base_sha)
                    and await self.manual.resolver.workflow_evidence_current(parse(PRSnapshot, row["snapshot"]))):
                return report
        return None

    async def _heartbeat(self, lease):
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            if not await self.repository.renew(lease):
                raise LeaseLost("Heartbeat lost ownership")

    async def execute(self, key, *, before_claim=None):
        self.manual.check_enabled()
        async with self._slot:
            if before_claim is not None:
                before_claim()
            lease = await self.repository.claim(key, self.worker_id)
            if lease is None:
                return
            work = beat = None
            try:
                async with asyncio.timeout(EXECUTION_SECONDS):
                    beat = asyncio.create_task(self._heartbeat(lease))
                    header = await self.repository.header(key)
                    _, request = await self.authorize_header(header, {"employee_id": lease.scope.owner_id})
                    graph = DurablePRGraph(self.manual, self.repository, lease).compiled
                    work = asyncio.create_task(graph.ainvoke({"actor_id": lease.scope.owner_id, "request": request},
                                                            config={"recursion_limit": 16}))
                    done, _ = await asyncio.wait((work, beat), return_when=asyncio.FIRST_COMPLETED)
                    if work in done:
                        await work
                    else:
                        await beat
            except LeaseLost:
                pass
            except RetryableInference as error:
                await self._fail(lease, "TRANSIENT_MODEL", error.code, retry=True)
            except HTTPException as error:
                if error.status_code in (401, 403, 404):
                    await self._fail(lease, "AUTHORIZATION_OR_SCOPE", "AUTHORIZATION_OR_SCOPE_REVOKED")
                elif error.status_code == 429 or error.status_code >= 500:
                    await self._fail(lease, "TRANSIENT_SOURCE", "SOURCE_UNAVAILABLE", retry=True)
                else:
                    # e.g. 409 (PR moved on) or 422: not an authorization loss, and retrying will not help.
                    await self._fail(lease, "SOURCE_REJECTED", "SOURCE_REQUEST_REJECTED")
            except (TimeoutError, httpx.HTTPError):
                await self._fail(lease, "TRANSIENT_INFRASTRUCTURE", "EXECUTION_UNAVAILABLE", retry=True)
            except InvalidWorkflowRecord:
                await self._fail(lease, "INTEGRITY", "INVALID_STORED_WORKFLOW")
            except PyMongoError:
                # A write acknowledgement may have been lost. Never overwrite an uncertain result;
                # the next owner reconciles the atomically stored document after lease expiry.
                pass
            except Exception:
                await self._fail(lease, "INTERNAL", "WORKFLOW_INTERNAL_FAILURE")
            finally:
                for task in (work, beat):
                    if task is not None:
                        task.cancel()
                await asyncio.gather(*(task for task in (work, beat) if task is not None), return_exceptions=True)

    async def _fail(self, lease, category, code, retry=False):
        try:
            await self.repository.fail(lease, category, code, retry=retry)
        except (LeaseLost, PyMongoError):
            pass

    async def run_ready(self, limit=20, *, before_claim=None):
        """Explicit restart/recovery pump; callers await it. Never registered at application startup."""
        self.manual.check_enabled()
        await self.repository.ensure_indexes()
        for key in await self.repository.ready_ids(limit):
            await self.execute(key, before_claim=before_claim)
