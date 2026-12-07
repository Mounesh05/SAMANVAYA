"""
Webhook Event Processor â€” Real-time event processing pipeline.

This is the CORE of Phase 1.1: transforms webhook events into intelligence-driven actions.

Pipeline:
  1. Receive webhook event â†’ Create WebhookEvent record
  2. Parse event â†’ Extract entities (PR, commit, review)
  3. Trigger intelligence analysis â†’ Risk detection
  4. Generate recommendations â†’ Role-aware AI
  5. Send notifications â†’ Event-driven coordination
  6. Update traceability graph â†’ Link entities

This addresses Critical Gaps #1, #4, #5, #6 from the vision analysis.
"""

import uuid
import asyncio
from typing import Dict, Any, List, Optional
from urllib.parse import urlencode
from datetime import datetime, timezone, timedelta
from fastapi import HTTPException

from domain.models.webhook_event import WebhookEvent
from repositories.webhook_event_repository import WebhookEventRepository
from repositories.pr_repository import PRRepository
from repositories.project_repository import ProjectRepository
from repositories.user_repository import UserRepository
from domain.services.github_sync_service import GitHubSyncService
from domain.services.ai_evidence_service import _repository
from domain.services.task_progress_service import apply_task_progress, apply_verification, start_tasks_from_push
from domain.services.qa_project_ci import import_completed_workflow
from domain.services.production_evidence import scoped_production_status
from domain.services.enhanced_notification_service import EnhancedNotificationService as NotificationService
from domain.services.traceability_service import TraceabilityService
from domain.services.recommendation_engine import RecommendationEngine
from intelligence.risk_engine import RiskEngine
import logging
import hashlib
import json
import re
import httpx
from pymongo.errors import DuplicateKeyError, PyMongoError
from fastapi import HTTPException

logger = logging.getLogger(__name__)


class WebhookEventProcessor:
    """
    Real-time webhook event processor.
    
    Orchestrates the complete pipeline from webhook receipt to notifications.
    """
    
    max_inflight = 4
    lease_seconds = 60
    poll_seconds = 5
    pr_workflow_runtime = None

    def __init__(self):
        self.event_repo = WebhookEventRepository()
        self.pr_repo = PRRepository()
        self.project_repo = ProjectRepository()
        self.user_repo = UserRepository()
        self.github_service = GitHubSyncService()
        self.notification_service = NotificationService()
        self.risk_engine = RiskEngine()
        self.traceability_service = TraceabilityService()
        self.recommendation_engine = RecommendationEngine()

    def _schedule_event(self, event_id: str) -> None:
        if not hasattr(self, "_tasks"):
            self._tasks = set()
            self._scheduled_ids = set()
        if len(self._tasks) >= self.max_inflight or event_id in self._scheduled_ids:
            return  # MongoDB retains the event for the next recovery poll.
        self._scheduled_ids.add(event_id)
        task = asyncio.create_task(self._process_event_async(event_id))
        self._tasks.add(task)
        def finished(done):
            self._tasks.discard(done)
            self._scheduled_ids.discard(event_id)
            if not done.cancelled() and done.exception():
                logger.error("Webhook worker failed", exc_info=done.exception())
        task.add_done_callback(finished)

    async def recover_once(self):
        available = self.max_inflight - len(getattr(self, "_tasks", ()))
        if available <= 0:
            return
        events = await self.event_repo.get_recoverable_events(datetime.now(timezone.utc), self.lease_seconds, available)
        for event in events:
            self._schedule_event(event["id"])

    async def start(self):
        """Poll persisted events at startup and throughout the application life."""
        await self.event_repo.ensure_indexes()
        self._recovery_task = asyncio.create_task(self._recover_loop())

    async def _recover_loop(self):
        while True:
            try:
                await self.recover_once()
            except Exception:
                logger.exception("Webhook recovery poll failed; will retry")
            await asyncio.sleep(self.poll_seconds)

    async def stop(self):
        recovery = getattr(self, "_recovery_task", None)
        if recovery:
            recovery.cancel()
            await asyncio.gather(recovery, return_exceptions=True)
        tasks = tuple(getattr(self, "_tasks", ()))
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _renew_lease(self, event_id, lease_id, owner):
        try:
            while True:
                await asyncio.sleep(self.lease_seconds / 3)
                if not await self.event_repo.renew(event_id, lease_id, datetime.now(timezone.utc), self.lease_seconds):
                    owner.cancel()
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Webhook lease renewal failed")
            owner.cancel()
    
    async def _get_project_team_lead(self, project_id: str) -> Optional[str]:
        """
        Look up the team lead for a project.
        
        Chain: Project -> team_id -> Team -> team_lead_id
        Returns: employee_id of the team lead, or None
        """
        try:
            project = await self.project_repo.find_by_id(project_id)
            if not project:
                return None
            
            team_id = project.get("team_id")
            if not team_id:
                return None
            
            from core.database import col
            team = await col("teams").find_one({"id": team_id})
            if not team:
                return None
            
            return team.get("team_lead_id")
        except Exception as e:
            logger.warning(f"Error looking up team lead for project {project_id}: {e}")
            return None
    
    async def _get_project_devops_members(self, project_id: str, repository: str) -> List[str]:
        """Delivery notifications follow the same assignment as DevOps reporting."""
        project = await self.project_repo.find_by_id(project_id)
        organization = (project or {}).get("org_id")
        if not isinstance(organization, str) or not organization.strip() or project.get("organization_id", organization) != organization:
            return []
        try:
            owner, name = await _repository(project_id, organization)
        except HTTPException as error:
            if error.status_code != 409:
                raise
            return []
        if repository.lower() != f"{owner}/{name}".lower():
            return []
        members = await self.user_repo.find_all({
            "role": "DEVOPS", "is_active": True, "org_id": organization, "project_ids": project_id,
        })
        return [m["employee_id"] for m in members if isinstance(m.get("employee_id"), str)
                and m.get("role") == "DEVOPS" and m.get("is_active") is True
                and m.get("org_id") == m.get("organization_id", organization) == organization
                and isinstance(m.get("project_ids"), list) and project_id in m["project_ids"]]
    
    async def process_github_event(
        self,
        event_type: str,
        payload: Dict[str, Any],
        signature: str,
        *,
        verified_delivery: bool = False,
    ) -> Dict[str, Any]:
        """
        Main entry point for GitHub webhook processing.
        
        Args:
            event_type: GitHub event type (X-GitHub-Event header)
            payload: Parsed JSON payload
            signature: Webhook signature (already verified)
        
        Returns:
            Processing result with event ID and status
        """
        # Create webhook event record
        event_id = f"WH-{uuid.uuid4().hex[:8].upper()}"
        event_action = payload.get("action", "")
        
        # Extract repository info
        repo_data = payload.get("repository")
        repository = repo_data.get("full_name") if isinstance(repo_data, dict) else None
        if not isinstance(repository, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise HTTPException(400, "A valid GitHub repository identity is required")
        
        # Try to match to a Samanvaya project
        project_id = await self._match_repository_to_project(repository)
        if not project_id:
            raise HTTPException(404, "GitHub repository is not registered")
        
        webhook_event = WebhookEvent(
            id=event_id,
            event_type=event_type,
            event_action=event_action,
            source="github",
            verified_delivery=verified_delivery,
            repository=repository,
            project_id=project_id,
            payload=payload,
            status="pending",
            created_at=datetime.now(timezone.utc).isoformat()
        )
        
        # Save event to database
        delivery_key = hashlib.sha256(json.dumps([event_type, payload], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        document = {**webhook_event.model_dump(), "delivery_key": delivery_key}
        if project_id and event_type == "deployment_status":
            project = await self.project_repo.find_by_id(project_id) or {}
            production = await scoped_production_status(payload, project, repository)
            if production:
                document["production"] = production
        await self.event_repo.collection.create_index("delivery_key", unique=True, sparse=True)
        try:
            await self.event_repo.insert(document)
        except DuplicateKeyError:
            existing = await self.event_repo.collection.find_one({"delivery_key": delivery_key})
            return {"event_id": existing["id"], "status": "accepted", "duplicate": True}
        
        logger.info(f"Webhook event {event_id} created: {event_type}.{event_action} from {repository}")
        
        # Process asynchronously (don't block webhook response)
        self._schedule_event(event_id)
        
        return {
            "event_id": event_id,
            "status": "accepted",
            "message": "Event queued for processing"
        }
    
    async def _process_event_async(self, event_id: str) -> None:
        """
        Process webhook event asynchronously.
        
        This is where the real work happens:
        - Risk analysis
        - AI recommendations
        - Notifications
        - Traceability updates
        """
        event_data = await self.event_repo.claim(event_id, datetime.now(timezone.utc), self.lease_seconds)
        if not event_data:
            return
        lease_id = event_data["lease_id"]
        heartbeat = asyncio.create_task(self._renew_lease(event_id, lease_id, asyncio.current_task()))
        try:
            event = WebhookEvent(**event_data)
            runtime = self.pr_workflow_runtime
            advisory = None
            if runtime is not None:
                try:
                    advisory = await runtime.submit_webhook(event)
                except (HTTPException, httpx.HTTPError, TimeoutError, PyMongoError):
                    if event.retry_count < 3:
                        raise
                    logger.warning("Automatic advisory intake exhausted retries for webhook %s", event.id)
            
            # Route to appropriate handler
            handler = self._get_event_handler(event.event_type)
            if not handler:
                logger.warning(f"No handler for event type: {event.event_type}")
                await self.event_repo.mark_completed(
                    event_id, datetime.now(timezone.utc).isoformat(),
                    triggers_executed=[],
                    risks_detected=[],
                    notifications_sent=[],
                    recommendations_created=[], lease_id=lease_id,
                )
                return
            
            # Process event
            result = await handler(event)
            if advisory is not None:
                result.setdefault("triggers_executed", []).append("pr_multi_agent_intake")
            
            # Mark as completed
            await self.event_repo.mark_completed(
                event_id,
                datetime.now(timezone.utc).isoformat(),
                triggers_executed=result.get("triggers_executed", []),
                risks_detected=result.get("risks_detected", []),
                notifications_sent=result.get("notifications_sent", []),
                recommendations_created=result.get("recommendations_created", []), lease_id=lease_id,
            )
            
            logger.info(f"Event {event_id} processed successfully")
            
        except asyncio.CancelledError:
            await self.event_repo.mark_failed(event_id, "Worker stopped", lease_id=lease_id,
                                              next_attempt_at=datetime.now(timezone.utc))
            raise
        except Exception as e:
            logger.error(f"Error processing event {event_id}: {str(e)}", exc_info=True)
            delay = min(300, 10 * 2 ** event_data["retry_count"])
            await self.event_repo.mark_failed(event_id, str(e), lease_id=lease_id,
                                              next_attempt_at=datetime.now(timezone.utc) + timedelta(seconds=delay))
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
    
    def _get_event_handler(self, event_type: str):
        """Get handler function for event type."""
        handlers = {
            "pull_request": self._handle_pull_request_event,
            "push": self._handle_push_event,
            "pull_request_review": self._handle_review_event,
            "pull_request_review_comment": self._handle_review_comment_event,
            "issues": self._handle_issues_event,
            "issue_comment": self._handle_issue_comment_event,
            "deployment": self._handle_deployment_event,
            "deployment_status": self._handle_deployment_status_event,
            "workflow_run": self._handle_workflow_run_event,
            "check_run": self._handle_check_run_event,
        }
        return handlers.get(event_type)
    
    async def _handle_pull_request_event(
        self, event: WebhookEvent
    ) -> Dict[str, Any]:
        """
        Handle pull_request events - the most important for intelligence pipeline.
        
        Actions:
        - opened: Sync PR, run risk analysis, trigger AI review, notify team lead
        - synchronize: Update PR, re-analyze, check for new risks
        - closed/merged: Update status, calculate delivery metrics
        - reopened: Re-analyze with fresh context
        """
        payload = event.payload
        action = event.event_action
        pr = payload.get("pull_request", {})
        repo = payload.get("repository", {})
        
        pr_number = pr.get("number")
        repo_full_name = repo.get("full_name", "")
        owner, repo_name = repo_full_name.split("/") if "/" in repo_full_name else ("", "")
        
        triggers_executed = []
        risks_detected = []
        notifications_sent = []
        recommendations_created = []
        
        # Critical actions that require full intelligence pipeline
        should_analyze = action in ("opened", "synchronize", "reopened")
        
        if should_analyze and event.project_id:
            # Step 1: Sync PR data from GitHub
            logger.info(f"Syncing PR #{pr_number} from {repo_full_name}")
            
            sync_result = await self.github_service.sync_pull_request(
                owner=owner,
                repo=repo_name,
                pr_number=pr_number,
                project_id=event.project_id,
                use_ai=True,
                use_deep_analysis=(action == "opened"),  # Deep analysis on first open
                triggered_by=f"webhook-{action}"
            )
            if sync_result.get("revision_superseded"):
                return {"triggers_executed": ["pr_sync", "superseded_revision"], "risks_detected": [],
                        "notifications_sent": [], "recommendations_created": []}
            
            triggers_executed.append("pr_sync")
            triggers_executed.append("risk_analysis")
            if (sync_result.get("quality_comparison") or {}).get("run_id"):
                triggers_executed.append("quality_comparison")
            if sync_result.get("algorithm_intelligence"):
                triggers_executed.append("algorithm_intelligence")
            
            if sync_result.get("ai_analysis"):
                triggers_executed.append("ai_review")
                ai = sync_result["ai_analysis"]
                issues = ai.get("critical_issues") or []
                # Sends work back only when the review completed, every critical issue cites a real analyzer
                # finding (the adapter drops uncited ones) and the AI rates the change high risk or worse.
                if (ai.get("status") == "completed" and issues
                        and str(ai.get("risk_level") or "").lower() in ("high", "critical")
                        and await apply_verification(
                        event.project_id, pr, False, "AI code review", "; ".join(map(str, issues[:3])))):
                    triggers_executed.append("task_progress")
            
            # Step 2: Extract risk information
            pr_data = sync_result["pr"]
            risk_analysis = sync_result["risk_analysis"]
            ai_analysis = sync_result.get("ai_analysis", {})
            
            risk_level = risk_analysis.get("risk_level", "unknown")
            risk_score = risk_analysis.get("risk_score", 0)
            
            # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
            # NEW: Phase 1.2 - Build Evidence Graph
            # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
            
            # Link PR to Tasks/Stories mentioned in description
            pr_description = pr.get("body", "")
            pr_title = pr.get("title", "")
            
            task_links = await self.traceability_service.link_pr_to_tasks(
                pr_id=pr_data["id"],
                pr_description=pr_description,
                pr_title=pr_title,
                project_id=event.project_id
            )
            
            if task_links:
                triggers_executed.append("task_linking")
                logger.info(f"Linked PR {pr_data['id']} to {len(task_links)} tasks/stories")
            
            # Link PR to modified files
            file_stats = sync_result.get("file_stats", {})
            changed_files = file_stats.get("changed_files", [])
            
            if changed_files:
                file_links = await self.traceability_service.link_pr_to_files(
                    pr_id=pr_data["id"],
                    changed_files=changed_files,
                    repository=repo_full_name
                )
                triggers_executed.append("file_linking")
                logger.info(f"Linked PR {pr_data['id']} to {len(file_links)} files")
            
            # Calculate blast radius
            if action == "opened":
                blast_radius = await self.traceability_service.calculate_blast_radius(
                    pr_id=pr_data["id"],
                    max_hops=2
                )
                triggers_executed.append("blast_radius_analysis")
                
                # If blast radius is large, increase risk
                if blast_radius.total_affected_entities > 10:
                    logger.warning(
                        f"PR {pr_data['id']} has large blast radius: "
                        f"{blast_radius.total_affected_entities} entities affected"
                    )
            
            # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
            
            # Step 3: Determine if risks warrant notification
            if risk_level in ("high", "critical") or (risk_score is not None and risk_score >= 70):
                risks_detected.append(f"PR-{pr_data['id']}-risk")
                
                # Step 4: Generate role-aware recommendations (Phase 1.3)
                try:
                    rec_ids = await self.recommendation_engine.generate_pr_recommendations(
                        pr_id=pr_data["id"],
                        pr_data=pr_data,
                        risk_analysis=risk_analysis,
                        ai_analysis=ai_analysis,
                        code_quality_report=sync_result.get("code_quality_report"),
                        project_id=event.project_id
                    )
                    recommendations_created.extend(rec_ids)
                    triggers_executed.append("recommendation_generation")
                    logger.info(f"Generated {len(rec_ids)} recommendations for PR {pr_data['id']}")
                except Exception as e:
                    logger.error(f"Error generating recommendations: {str(e)}")
                
                # Step 5: Send notifications to relevant roles
                notifications = await self._notify_pr_risks(
                    pr_data=pr_data,
                    risk_level=risk_level,
                    risk_score=risk_score,
                    action=action,
                    ai_analysis=ai_analysis,
                    project_id=event.project_id
                )
                notifications_sent.extend(notifications)
            
            elif action == "opened":
                # Even low-risk PRs notify the lead on open
                notifications = await self._notify_pr_opened(
                    pr_data=pr_data,
                    risk_level=risk_level,
                    project_id=event.project_id
                )
                notifications_sent.extend(notifications)
        
        elif action == "closed":
            # Handle PR closed/merged
            merged = pr.get("merged", False)
            
            if merged:
                triggers_executed.append("pr_merged")
                # TODO: Trigger delivery metrics calculation
            else:
                triggers_executed.append("pr_closed")
            # Closing can produce a new squash/merge SHA. Refresh the stored
            # PR and task together. A delayed close can arrive after a reopen.
            if event.project_id and pr.get("head", {}).get("sha") and pr_number:
                sync_result = await self.github_service.sync_pull_request(
                    owner, repo_name, pr_number, event.project_id, use_ai=False,
                    triggered_by="webhook-closed",
                )
                triggers_executed.append("pr_sync")
                if sync_result.get("task_progress"):
                    triggers_executed.append("task_progress")
            elif await apply_task_progress(event.project_id, pr):
                triggers_executed.append("task_progress")
        elif action in ("ready_for_review", "converted_to_draft"):
            if await apply_task_progress(event.project_id, pr):
                triggers_executed.append("task_progress")
        
        return {
            "triggers_executed": triggers_executed,
            "risks_detected": risks_detected,
            "notifications_sent": notifications_sent,
            "recommendations_created": recommendations_created
        }
    
    async def _handle_push_event(self, event: WebhookEvent) -> Dict[str, Any]:
        """
        Handle push events.
        
        Actions:
        - Track commit activity
        - Detect hotspot files (frequently changed files)
        - Monitor for direct pushes to main (potential risk)
        """
        payload = event.payload
        ref = payload.get("ref", "")
        commits = payload.get("commits", [])
        pusher = payload.get("pusher", {}).get("name", "unknown")
        
        triggers_executed = ["commit_tracking"]
        risks_detected = []
        notifications_sent = []
        
        # Check if push to main/master without PR (risk signal)
        branch = ref.replace("refs/heads/", "") if ref.startswith("refs/heads/") else ref
        
        if branch in ("main", "master") and event.project_id:
            # Direct push to main - potential risk
            risks_detected.append(f"direct-push-main-{uuid.uuid4().hex[:8]}")
            
            # Look up actual team lead
            team_lead_id = await self._get_project_team_lead(event.project_id)
            
            if team_lead_id:
                notification_id = await self.notification_service.notify(
                    user_id=team_lead_id,
                    notification_type="direct_push_main",
                    title=f"Direct push to {branch}",
                    body=f"{pusher} pushed {len(commits)} commit(s) directly to {branch} branch",
                    link=f"/activity/{event.repository}"
                )
                notifications_sent.append(notification_id["id"])
        elif event.project_id and commits:
            login = (payload.get("sender") or {}).get("login") or pusher
            if any("to" in r for r in await start_tasks_from_push(event.project_id, branch, commits, login)):
                triggers_executed.append("task_progress")
        
        return {
            "triggers_executed": triggers_executed,
            "risks_detected": risks_detected,
            "notifications_sent": notifications_sent,
            "recommendations_created": []
        }
    
    async def _handle_review_event(self, event: WebhookEvent) -> Dict[str, Any]:
        """
        Handle pull_request_review events.
        
        Actions:
        - Track review status
        - Notify PR author
        - Update PR status based on approvals
        """
        payload = event.payload
        review = payload.get("review", {})
        pr = payload.get("pull_request", {})
        
        reviewer = review.get("user", {}).get("login", "")
        pr_author = pr.get("user", {}).get("login", "")
        pr_number = pr.get("number")
        review_state = review.get("state", "")
        
        notifications_sent = []
        triggers = ["review_tracking"]

        # Changes requested -> the named tasks go back to in progress;
        # an approval keeps them in review (task progress is idempotent).
        if str(review_state).lower() in ("approved", "changes_requested"):
            if await apply_task_progress(event.project_id, pr, [review]):
                triggers.append("task_progress")

        # Notify PR author
        if pr_author and pr_author != reviewer:
            state_labels = {
                "approved": "✅ approved",
                "changes_requested": "📄 requested changes on",
                "commented": "💬 commented on",
            }
            label = state_labels.get(review_state, review_state)
            
            notification = await self.notification_service.notify(
                user_id=pr_author,
                notification_type="pr_review_received",
                title=f"PR #{pr_number} reviewed",
                body=f"{reviewer} {label} your PR",
                link=f"/pr/{pr_number}"
            )
            notifications_sent.append(notification["id"])
        
        return {
            "triggers_executed": triggers,
            "risks_detected": [],
            "notifications_sent": notifications_sent,
            "recommendations_created": []
        }
    
    async def _handle_review_comment_event(self, event: WebhookEvent) -> Dict[str, Any]:
        """Handle pull_request_review_comment events."""
        # Similar to review but for inline comments
        return {
            "triggers_executed": ["comment_tracking"],
            "risks_detected": [],
            "notifications_sent": [],
            "recommendations_created": []
        }
    
    async def _handle_issues_event(self, event: WebhookEvent) -> Dict[str, Any]:
        """Handle issues events (bug reports)."""
        # Track bug creation/updates
        # TODO: Phase 2.1 - Link bugs to PRs/code changes
        
        return {
            "triggers_executed": ["issue_tracking"],
            "risks_detected": [],
            "notifications_sent": [],
            "recommendations_created": []
        }
    
    async def _handle_issue_comment_event(self, event: WebhookEvent) -> Dict[str, Any]:
        """Handle issue_comment events."""
        return {
            "triggers_executed": ["comment_tracking"],
            "risks_detected": [],
            "notifications_sent": [],
            "recommendations_created": []
        }
    
    async def _handle_deployment_event(self, event: WebhookEvent) -> Dict[str, Any]:
        """
        Handle deployment events.
        
        Critical for operational risk tracking.
        """
        # Track deployment attempts
        # TODO: Phase 2.1 - Link deployments to PRs
        # TODO: Phase 2.3 - Integrate with CI/CD platforms
        
        return {
            "triggers_executed": ["deployment_tracking"],
            "risks_detected": [],
            "notifications_sent": [],
            "recommendations_created": []
        }
    
    async def _handle_deployment_status_event(self, event: WebhookEvent) -> Dict[str, Any]:
        """
        Handle deployment_status events.
        
        Track success/failure of deployments.
        """
        payload = event.payload
        deployment_status = payload.get("deployment_status", {})
        state = deployment_status.get("state", "")
        
        risks_detected = []
        notifications_sent = []
        
        if state in ("success", "failure", "error") and event.project_id:
            deployment = payload.get("deployment", {})
            where = deployment.get("environment") or deployment_status.get("environment") or "deployment"
            feedback = f"Deployment to {where} {state}: {deployment_status.get('description') or ''}".strip()
            await apply_verification(event.project_id, deployment.get("ref") or "", state == "success",
                                     f"Deployment to {where}", feedback, raise_defect=True)

        if state in ("failure", "error") and event.project_id:
            # Deployment failed - critical risk
            risks_detected.append(f"deployment-failure-{uuid.uuid4().hex[:8]}")
            
            # Look up actual DevOps members
            devops_members = await self._get_project_devops_members(event.project_id, event.repository)
            
            params = {"repository": event.repository}
            deployment_id = payload.get("deployment", {}).get("id")
            if type(deployment_id) is int and deployment_id > 0:
                params["deployment_id"] = deployment_id
            for member_id in devops_members:
                notification = await self.notification_service.notify(
                    user_id=member_id,
                    notification_type="deployment_failed",
                    title="Deployment Failed",
                    body=f"Deployment failed for {event.repository}",
                    link=f"/deployments?{urlencode(params)}"
                )
                notifications_sent.append(notification["id"])
        
        return {
            "triggers_executed": ["deployment_status_tracking"],
            "risks_detected": risks_detected,
            "notifications_sent": notifications_sent,
            "recommendations_created": []
        }
    
    async def _handle_workflow_run_event(self, event: WebhookEvent) -> Dict[str, Any]:
        """
        Handle workflow_run events (GitHub Actions).
        
        Critical for CI/CD intelligence.
        """
        payload = event.payload
        workflow_run = payload.get("workflow_run", {})
        conclusion = workflow_run.get("conclusion", "")
        
        risks_detected = []
        
        triggers = ["ci_tracking"]
        try:
            if await import_completed_workflow(event):
                triggers.append('qa_test_results_imported')
        except (httpx.HTTPError, TimeoutError, PyMongoError):
            if event.retry_count < 3:
                raise
            logger.warning('QA test report import exhausted retries for webhook %s', event.id)
        except (HTTPException, ValueError, KeyError):
            logger.warning('QA test report import could not verify evidence for webhook %s', event.id)
        if conclusion == "failure":
            risks_detected.append(f"ci-failure-{uuid.uuid4().hex[:8]}")
        if conclusion in ("success", "failure") and event.project_id and (
                conclusion == "failure" or await self._all_runs_passed(payload, workflow_run.get("head_sha"))):
            name = workflow_run.get("name") or "CI"
            feedback = f"Workflow '{name}' concluded {conclusion}. Logs: {workflow_run.get('html_url') or 'n/a'}"
            if await apply_verification(event.project_id, workflow_run.get("head_branch") or "",
                                        conclusion == "success", f"CI '{name}'", feedback, raise_defect=True):
                triggers.append("task_progress")
        
        return {
            "triggers_executed": triggers,
            "risks_detected": risks_detected,
            "notifications_sent": [],
            "recommendations_created": []
        }
    
    async def _handle_check_run_event(self, event: WebhookEvent) -> Dict[str, Any]:
        """
        Handle check_run events (CI checks).
        """
        payload = event.payload
        check_run = payload.get("check_run", {})
        conclusion = check_run.get("conclusion", "")
        
        risks_detected = []
        
        if conclusion in ("failure", "cancelled", "timed_out"):
            risks_detected.append(f"check-failure-{uuid.uuid4().hex[:8]}")
        
        return {
            "triggers_executed": ["check_tracking"],
            "risks_detected": risks_detected,
            "notifications_sent": [],
            "recommendations_created": []
        }
    
    # Helper methods

    async def _all_runs_passed(self, payload: Dict[str, Any], sha: Optional[str]) -> bool:
        """One green workflow (say, lint) is not verification: every Actions run on the commit must have
        passed. Pending, failed or unreadable runs mean no automatic completion."""
        from integrations.github.ci_evidence import collect_actions_ci
        owner, _, repo = str((payload.get("repository") or {}).get("full_name") or "").partition("/")
        try:
            evidence = await collect_actions_ci(self.github_service.api_service.client, owner, repo, sha or "")
        except Exception:
            logger.exception("Could not read the Actions runs for %s/%s@%s", owner, repo, sha)
            return False
        return evidence.get("reported_outcome") == "success"
    
    async def _match_repository_to_project(
        self, repository: str
    ) -> Optional[str]:
        """
        Match GitHub repository to Samanvaya project.
        
        Repository names are case-insensitive. Avoid choosing between projects
        if the same repository was configured more than once.
        """
        try:
            from core.database import col
            from urllib.parse import urlparse
            owner, name = repository.split("/")
            configs = await col("github_project_configs").find({
                "repository_owner": {"$regex": "^" + re.escape(owner) + "$", "$options": "i"},
                "repository_name": {"$regex": "^" + re.escape(name) + "$", "$options": "i"},
            }).limit(2).to_list(2)
            if len(configs) == 1:
                binding = configs[0]
                project_id = binding.get("project_id")
                if not isinstance(project_id, str) or not project_id:
                    return None
                project = await self.project_repo.find_by_id(project_id)
                org = PRRepository._organization(project or {})
                if org and all(binding.get(key, org) == org for key in ("org_id", "organization_id")):
                    return project_id
                return None
            if configs:
                return None
            # Preserve legacy exact mappings for ordinary risk/security workflows.
            projects = await self.project_repo.find_all({})
            matches = []
            for project in projects:
                parsed = urlparse(project.get("code_repo_url", ""))
                path = parsed.path.strip("/").removesuffix(".git")
                if (PRRepository._organization(project) and parsed.hostname == "github.com"
                        and path.lower() == repository.lower()):
                    matches.append(project["id"])
            if len(matches) == 1:
                return matches[0]
            
            # No match found
            return None
            
        except Exception as e:
            logger.warning(f"Error matching repository to project: {str(e)}")
            return None
    
    async def _notify_pr_risks(
        self,
        pr_data: Dict[str, Any],
        risk_level: str,
        risk_score: int,
        action: str,
        ai_analysis: Dict[str, Any],
        project_id: str
    ) -> List[str]:
        """
        Send notifications for high-risk PRs.
        
        Returns:
            List of notification IDs
        """
        notification_ids = []
        
        # Look up actual team lead for project
        team_lead_id = await self._get_project_team_lead(project_id)
        
        critical_issues = ai_analysis.get("critical_issues", [])
        risk_factors = ai_analysis.get("risk_factors", [])
        
        emoji = "🔴" if risk_level == "critical" else "🟡"
        
        body_parts = [
            f"Risk Score: {risk_score}/100",
        ]
        
        if critical_issues:
            body_parts.append(f"Critical Issues: {len(critical_issues)}")
        
        if risk_factors:
            body_parts.append(f"Risk Factors: {', '.join(risk_factors[:2])}")
        
        # Notify team lead
        if team_lead_id:
            notification = await self.notification_service.notify(
                user_id=team_lead_id,
                notification_type="pr_high_risk",
                title=f"{emoji} High Risk PR #{pr_data.get('number')}",
                body=" | ".join(body_parts),
                link=f"/pr/{pr_data['id']}"
            )
            notification_ids.append(notification["id"])
        
        # Also notify PR author with recommendations
        pr_author = pr_data.get("author")
        if pr_author:
            recommendations = ai_analysis.get("recommendations", [])
            rec_text = recommendations[0] if recommendations else "Review recommended"
            
            notification = await self.notification_service.notify(
                user_id=pr_author,
                notification_type="pr_risk_feedback",
                title="âš ï¸ Risk detected in your PR",
                body=f"Recommendation: {rec_text}",
                link=f"/pr/{pr_data['id']}"
            )
            notification_ids.append(notification["id"])
        
        return notification_ids
    
    async def _notify_pr_opened(
        self,
        pr_data: Dict[str, Any],
        risk_level: str,
        project_id: str
    ) -> List[str]:
        """
        Send notifications for newly opened PRs (even low risk).
        """
        notification_ids = []
        
        # Look up actual team lead
        team_lead_id = await self._get_project_team_lead(project_id)
        
        risk_emoji = {
            "low": "🟢",
            "medium": "🟡",
            "high": "🟠",
            "critical": "🔴"
        }
        
        category = "pr_opened"
        if team_lead_id and await self.notification_service.allows_optional_notification(team_lead_id, category):
            notification = await self.notification_service.notify(
                user_id=team_lead_id,
                notification_type=category,
                title=f"New PR #{pr_data.get('number')} opened",
                body=f"{risk_emoji.get(risk_level, '⚪')} Risk: {risk_level} | {pr_data.get('title', 'Untitled')}",
                link=f"/pr/{pr_data['id']}"
            )
            notification_ids.append(notification["id"])
        
        return notification_ids

