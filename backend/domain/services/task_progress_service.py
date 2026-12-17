"""
Task progress from pull requests.

A pull request that names a task ID (TSK-XXXXXXXX) in its title, branch name
or description moves that task along the normal task workflow:

    pull request open (not draft)          -> review
    draft, or latest decisive review asked
    for changes                            -> in_progress
    merged by, or approved by, a teammate   -> done
    merged by the author with no approval  -> review (QA or a Lead signs it off)
    closed without merging                 -> in_progress

Safety rules:
- Only tasks in the same project as the repository are moved.
- Only tasks assigned to the pull request's author (matched through the
  employee's GitHub username) are moved.
- Every step goes through WorkflowService.transition_task, so the workflow
  rules apply and each step is recorded in the task's history as made by
  GitHub. Steps are never skipped (todo -> in_progress -> review -> done).
- Blocked tasks are left alone (someone flagged them on purpose), and a done
  task is never reopened automatically.
- Applying the same pull request state twice changes nothing.
"""

import logging
import re
from collections import deque
from typing import Any, Optional

from domain.models.workflow import TASK_WORKFLOW
from domain.services.workflow_service import WorkflowService
from repositories.task_repository import TaskRepository
from repositories.user_repository import UserRepository

logger = logging.getLogger(__name__)

TASK_ID_PATTERN = re.compile(r"\bTSK-[0-9A-F]{8}\b", re.IGNORECASE)
GITHUB_ACTOR_ID = "github"
DECISIVE_REVIEWS = {"APPROVED", "CHANGES_REQUESTED"}


def task_ids_in(pr: dict) -> list[str]:
    """Task IDs named in the pull request title, branch name or description, in order."""
    text = " ".join([
        pr.get("title") or "",
        (pr.get("head") or {}).get("ref") or "",
        pr.get("body") or "",
    ])
    seen: dict[str, None] = {}
    for match in TASK_ID_PATTERN.findall(text):
        seen.setdefault(match.upper(), None)
    return list(seen)


def target_status(pr: dict, reviews: Optional[list] = None) -> Optional[str]:
    """The task status this pull request state stands for."""
    if pr.get("merged") or pr.get("merged_at"):
        return "done"
    if pr.get("state") == "closed":
        return "in_progress"
    if pr.get("draft"):
        return "in_progress"
    decisive = [r for r in (reviews or []) if str(r.get("state", "")).upper() in DECISIVE_REVIEWS]
    decisive.sort(key=lambda r: r.get("submitted_at") or "")
    if decisive and str(decisive[-1].get("state")).upper() == "CHANGES_REQUESTED":
        return "changes_requested"
    return "review"


def workflow_path(current: str, target: str) -> Optional[list[str]]:
    """Shortest list of steps from current to target along the task workflow,
    never passing through 'blocked'. [] when already there, None if unreachable."""
    if current == target:
        return []
    queue = deque([(current, [])])
    visited = {current}
    while queue:
        status, path = queue.popleft()
        for nxt in TASK_WORKFLOW.get(status, []):
            if nxt in visited or nxt == "blocked":
                continue
            if nxt == target:
                return path + [nxt]
            visited.add(nxt)
            queue.append((nxt, path + [nxt]))
    return None


class TaskProgressService:
    """Moves tasks named in a pull request to match the pull request's state."""

    def __init__(self):
        self.task_repo = TaskRepository()
        self.user_repo = UserRepository()
        self.workflow = WorkflowService()

    async def _user_by_login(self, login: str) -> Optional[dict]:
        if not login:
            return None
        return await self.user_repo.find_one({
            "github_username": {"$regex": f"^{re.escape(login)}$", "$options": "i"},
            "is_active": {"$ne": False},
        })

    async def _author_employee_id(self, login: str) -> Optional[str]:
        user = await self._user_by_login(login)
        return user.get("employee_id") if user else None

    async def _trusted_reviews(self, project_id: str, reviews: Optional[list], author_login: str) -> list:
        """Only reviews by a known Samanvaya user with access to the project, other than the author, move tasks."""
        from fastapi import HTTPException
        from core.authorization import verify_project_access
        trusted = []
        for review in reviews or []:
            login = (review.get("user") or {}).get("login") or ""
            reviewer = None if login.lower() == author_login.lower() else await self._user_by_login(login)
            if not reviewer:
                continue
            try:
                await verify_project_access(reviewer, project_id)
            except HTTPException:
                continue
            trusted.append(review)
        return trusted

    async def _second_person(self, project_id: str, pr: dict, trusted: Optional[list], author_login: str) -> bool:
        """Four-eyes on a merge: a teammate (usually the Lead) merged it or approved it."""
        return (any(str(review.get("state", "")).upper() == "APPROVED" for review in trusted or [])
                or bool(await self._trusted_reviews(project_id, [{"user": pr.get("merged_by")}], author_login)))

    async def apply(self, project_id: Optional[str], pr: dict, reviews: Optional[list] = None,
                    only_from: Optional[set] = None, source: Optional[str] = None) -> list[dict[str, Any]]:
        """Move the tasks this pull request names. Returns one entry per task:
        {task_id, from, to, steps} when moved, or {task_id, skipped} with the reason."""
        task_ids = task_ids_in(pr)
        if not task_ids or not project_id:
            return []
        number = pr.get("number")
        login = (pr.get("user") or {}).get("login", "")
        if reviews:
            reviews = await self._trusted_reviews(project_id, reviews, login)
        target = target_status(pr, reviews)
        if target == "done" and not await self._second_person(project_id, pr, reviews, login):
            target = "review"
        author_id = await self._author_employee_id(login)

        results = []
        for task_id in task_ids:
            task = await self.task_repo.find_one({"id": task_id})
            if not task:
                results.append({"task_id": task_id, "skipped": "No task with this ID"})
                continue
            if task.get("project_id") != project_id:
                results.append({"task_id": task_id, "skipped": "Task belongs to another project"})
                continue
            if not author_id or task.get("assignee_id") != author_id:
                results.append({"task_id": task_id, "skipped": f"Pull request author {login or 'unknown'} is not the task's assignee"})
                continue
            current = task.get("status") or "todo"
            if only_from and current not in only_from:
                results.append({"task_id": task_id, "skipped": f"Task is {current}"})
                continue
            if current == "blocked":
                results.append({"task_id": task_id, "skipped": "Task is blocked; move it manually"})
                continue
            if current == "done" and target != "done":
                results.append({"task_id": task_id, "skipped": "Task is done; reopen it manually"})
                continue
            steps = workflow_path(current, target)
            if not steps:
                results.append({"task_id": task_id, "from": current, "to": current, "steps": []})
                continue
            moved_to = current
            try:
                for step in steps:
                    await self.workflow.transition_task(
                        task_id,
                        step,
                        user_id=GITHUB_ACTOR_ID,
                        user_name=f"GitHub ({source or f'PR #{number}'})",
                        reason=f"Work started: {source}" if source
                        else f"Pull request #{number} is {self._describe(pr, target)}",
                    )
                    moved_to = step
            except ValueError as error:
                # Someone moved the task meanwhile; keep what was applied.
                logger.info("Task %s auto-progress stopped at %s: %s", task_id, moved_to, error)
            results.append({"task_id": task_id, "from": current, "to": moved_to,
                            "steps": steps[: steps.index(moved_to) + 1] if moved_to in steps else []})
        return results

    @staticmethod
    def _describe(pr: dict, target: str) -> str:
        if pr.get("merged") or pr.get("merged_at"):
            return "merged" if target == "done" else "merged without a teammate's approval; QA or a Lead signs it off"
        if pr.get("state") == "closed":
            return "closed without merging"
        if pr.get("draft"):
            return "a draft"
        return "waiting for review" if target == "review" else "back with changes requested"


async def apply_task_progress(project_id: Optional[str], pr: dict, reviews: Optional[list] = None) -> list[dict]:
    """Best-effort wrapper: task progress never makes a pull request sync fail."""
    try:
        return await TaskProgressService().apply(project_id, pr, reviews)
    except Exception:  # pragma: no cover - logged, never raised to the caller
        logger.exception("Task auto-progress failed for PR #%s", pr.get("number"))
        return []


async def start_tasks_from_push(project_id: Optional[str], branch: str, commits: list, login: str) -> list[dict]:
    """A push naming a TSK-ID (branch or commit message) by the assignee starts a To Do task, or resumes one
    sent back with changes requested. Later pushes never pull a task back out of review."""
    pseudo_pr = {"title": " ".join(c.get("message") or "" for c in commits), "head": {"ref": branch},
                 "draft": True, "user": {"login": login}}
    try:
        return await TaskProgressService().apply(project_id, pseudo_pr, only_from={"todo", "changes_requested"},
                                                 source=f"push to {branch}")
    except Exception:  # pragma: no cover - logged, never raised to the webhook
        logger.exception("Task auto-start failed for push to %s", branch)
        return []


VERIFIED_BY_PIPELINE_ROLES = frozenset({"QA", "DEVOPS"})


async def apply_verification(project_id: Optional[str], ref: str | dict, passed: bool, source: str, feedback: str = "",
                             *, raise_defect: bool = False, complete_on_pass: bool = True) -> list[dict]:
    """Automated evidence (CI run, deployment, AI review) for the tasks named in a branch or ref.

    Only work waiting in Review is touched. A failure sends it to changes_requested with the feedback,
    notifies the assignee and (for CI/deployments) opens a defect for them. A pass verifies QA/DevOps
    work, whose evidence is the pipeline; developer work is still completed by the merge.
    """
    task_ids = task_ids_in(ref if isinstance(ref, dict) else {"head": {"ref": ref}})  # a branch, or a whole PR
    if not project_id or not task_ids:
        return []
    service = TaskProgressService()
    results = []
    for task_id in task_ids:
        try:
            task = await service.task_repo.find_one({"id": task_id})
            if not task or task.get("project_id") != project_id or task.get("status") != "review":
                continue
            assignee = await service.user_repo.find_one({"employee_id": task.get("assignee_id")}) or {}
            if passed:
                if not complete_on_pass or str(assignee.get("role", "")).upper() not in VERIFIED_BY_PIPELINE_ROLES:
                    continue
                target, reason = "done", f"Verified: {source} passed"
            else:
                target, reason = "changes_requested", f"{source} failed: {feedback}"[:500]
            await service.workflow.transition_task(task_id, target, user_id=GITHUB_ACTOR_ID,
                                                   user_name=f"Samanvaya ({source})", reason=reason)
            if not passed:
                await _send_back(task, source, feedback, raise_defect)
            results.append({"task_id": task_id, "from": "review", "to": target})
        except Exception:  # pragma: no cover - logged, never raised to the webhook
            logger.exception("Verification of task %s from %s failed", task_id, source)
    return results


async def _send_back(task: dict, source: str, feedback: str, raise_defect: bool) -> None:
    import uuid
    from datetime import datetime, timezone
    from domain.services.enhanced_notification_service import EnhancedNotificationService
    from repositories.qa_repository import QARepository
    assignee = task.get("assignee_id")
    if raise_defect:
        now = datetime.now(timezone.utc).isoformat()
        repo = QARepository()
        await repo.insert(repo.defects, {
            "id": f"QAB-{uuid.uuid4().hex[:8].upper()}", "project_id": task["project_id"], "task_id": task["id"],
            "story_id": task.get("story_id"), "test_case_id": None, "execution_id": None,
            "title": f"{source} failed for {task['id']}"[:200], "description": (feedback or f"{source} failed")[:8000],
            "steps_to_reproduce": "", "expected_result": f"{source} passes", "actual_result": (feedback or "")[:4000],
            "severity": "high", "priority": "high", "status": "OPEN",
            "reporter_id": GITHUB_ACTOR_ID, "reporter_name": f"Samanvaya ({source})", "assignee_id": assignee,
            "history": [{"status": "OPEN", "actor_id": GITHUB_ACTOR_ID, "at": now}], "created_at": now, "updated_at": now,
        })
    if assignee:
        await EnhancedNotificationService().notify(
            user_id=assignee, notification_type="task_changes_requested",
            title=f"{task['id']}: changes requested by {source}", body=(feedback or f"{source} failed")[:500],
            link=f"/tasks?task={task['id']}")
