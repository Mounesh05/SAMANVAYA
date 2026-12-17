"""One lifecycle-owned sequential poller; MongoDB leases fence competing processes."""

import asyncio
import logging

from fastapi import HTTPException

from core.config import settings
from domain.services.pr_workflow_durable import DurablePRWorkflowService
from domain.services.pr_multi_agent_service import ManualPRWorkflowService
from domain.models.pr_multi_agent import ManualPRRequest
from domain.services.pr_multi_agent_evidence import pr_revisions
from pydantic import ValidationError

logger = logging.getLogger(__name__)


def require_manual_workflow():
    ManualPRWorkflowService.check_enabled()
    if not settings.PR_MULTI_AGENT_MANUAL_ENABLED:
        raise HTTPException(404, "Manual PR analysis is disabled")


def require_worker():
    ManualPRWorkflowService.check_enabled()
    if not (settings.PR_MULTI_AGENT_MANUAL_ENABLED or settings.PR_MULTI_AGENT_AUTO_ENABLED):
        raise HTTPException(404, "PR analysis intake is disabled")


class PRWorkflowRuntime:
    poll_seconds = 2

    def __init__(self, service_factory=DurablePRWorkflowService):
        self._factory = service_factory
        self._service = None
        self._task = None
        self._wake = asyncio.Event()
        self._intake = asyncio.Lock()
        self._lifecycle = asyncio.Lock()

    @property
    def service(self):
        if self._service is None:
            self._service = self._factory()
        return self._service

    @property
    def running(self):
        return self._task is not None and not self._task.done()

    async def start(self):
        async with self._lifecycle:
            try:
                require_worker()
            except HTTPException:
                return
            if not self.running:
                self._task = asyncio.create_task(self._loop(), name="manual-pr-workflow")

    async def stop(self):
        async with self._lifecycle:
            if self._task is not None:
                self._task.cancel()
                await asyncio.gather(self._task, return_exceptions=True)
                self._task = None

    async def submit(self, request, user):
        return await self._submit(request, user, check=require_manual_workflow)

    async def submit_webhook(self, event):
        if not (settings.PR_MULTI_AGENT_INTERNAL_ENABLED and settings.PR_MULTI_AGENT_AUTO_ENABLED
                and settings.ENVIRONMENT in {"development", "test"} and event.verified_delivery and event.source == "github"
                and event.event_type == "pull_request" and event.event_action in {"opened", "reopened", "synchronize"}):
            return
        actor = settings.PR_MULTI_AGENT_AUTO_PROJECT_ACTORS.get(event.project_id)
        if not actor:
            return
        pr = event.payload.get("pull_request")
        try:
            number = event.payload.get("number")
            if type(number) is not int:
                return
            head, base = pr_revisions(pr, event.repository, number)
            request = ManualPRRequest(project_id=event.project_id, pr_number=number, expected_head_sha=head)
            return await self._submit(request, {"employee_id": actor}, check=self.check_automatic,
                               expected_target=(event.repository, base))
        except ValidationError:
            return
        except HTTPException as exc:
            if exc.status_code not in {403, 404, 409}:
                raise

    @staticmethod
    def check_automatic():
        ManualPRWorkflowService.check_enabled()
        if not settings.PR_MULTI_AGENT_AUTO_ENABLED:
            raise HTTPException(404, "Automatic PR analysis is disabled")

    async def _submit(self, request, user, *, check, expected_target=None):
        check()
        if not self.running:
            raise HTTPException(503, "Manual PR analysis worker is unavailable")
        # Do not create a background task per request or accumulate evidence-collection waiters.
        if self._intake.locked():
            raise HTTPException(429, "Another manual request is being prepared. Retry shortly.")
        async with self._intake:
            result = await self.service.start(request, user, expected_target=expected_target, check_intake=check)
        self._wake.set()
        return result

    async def _loop(self):
        failures = 0
        while True:
            try:
                require_worker()
            except HTTPException:
                return
            self._wake.clear()
            try:
                await self.service.run_ready(limit=1, before_claim=require_worker)
                from domain.services.pr_report_release_attachment import resume_ready
                await resume_ready(self.service)  # MAS-13 restart recovery
                failures = 0
            except Exception:
                failures += 1
                logger.exception("Manual PR workflow poll failed (%d in a row); retrying", failures)
            try:
                # Back off on repeated failures (capped at 60 s) so a broken dependency does not flood the log.
                await asyncio.wait_for(self._wake.wait(), min(60, self.poll_seconds * 2 ** min(failures, 5)))
            except TimeoutError:
                pass
