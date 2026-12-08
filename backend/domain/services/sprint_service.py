"""
Sprint service for sprint management and Plan vs Reality logic.
"""

from datetime import datetime, timezone
from typing import Optional
import uuid
from pymongo.errors import DuplicateKeyError
from repositories.sprint_repository import SprintRepository
from repositories.story_repository import StoryRepository
from repositories.task_repository import TaskRepository
from domain.models.sprint import SprintCreate, Sprint

# A sprint only moves forward, one step at a time.
NEXT_STATUS = {"planning": "active", "active": "completed"}


async def sprint_work(story_repo, task_repo, sprint_id: str) -> tuple[list, list]:
    """A sprint's work items and the blocked ones among them.

    Draft stories are proposals, not committed scope. Tasks without a story are
    work items in their own right. A blocked task blocks its unfinished story,
    which still counts once.
    """
    stories = [s for s in await story_repo.find_by_sprint(sprint_id) if s.get("status") != "draft"]
    held_up = {t["story_id"] for t in await task_repo.find_blocked_by_stories([s["id"] for s in stories])} if stories else set()
    items = [*stories, *(t for t in await task_repo.find_by_sprint(sprint_id) if not t.get("story_id"))]
    blocked = [i for i in items if i.get("status") == "blocked"
               or i["id"] in held_up and i.get("status") != "done"]
    return items, blocked


def work_points(items: list) -> int:
    return sum(item.get("points", item.get("story_points", 1)) for item in items)


class SprintNotFound(LookupError):
    """No sprint has this ID."""


class SprintStatusConflict(ValueError):
    """The requested status change is not allowed from the sprint's current state."""


class SprintService:
    """Service for sprint operations."""

    def __init__(self):
        self.sprint_repo = SprintRepository()
        self.story_repo = StoryRepository()
        self.task_repo = TaskRepository()

    async def create_sprint(self, sprint_data: SprintCreate) -> Sprint:
        """
        Create a new sprint.
        
        Args:
            sprint_data: Sprint creation data
        
        Returns:
            Created sprint
        """
        sprint_doc = {
            "id": f"SPR-{uuid.uuid4().hex[:8].upper()}",
            "name": sprint_data.name,
            "project_id": sprint_data.project_id,
            "goal": sprint_data.goal,
            "start_date": sprint_data.start_date,
            "end_date": sprint_data.end_date,
            "status": "planning",
            "velocity": None,
            "completion_pct": 0.0,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

        await self.sprint_repo.insert(sprint_doc)

        return Sprint(**sprint_doc)

    async def get_sprint(self, sprint_id: str) -> Optional[Sprint]:
        """Get sprint by ID."""
        sprint = await self.sprint_repo.find_by_id(sprint_id)
        return Sprint(**sprint) if sprint else None

    async def get_active_sprint(self, project_id: str) -> Optional[Sprint]:
        """Get the active sprint for a project."""
        sprint = await self.sprint_repo.find_active(project_id)
        return Sprint(**sprint) if sprint else None

    async def change_status(self, sprint_id: str, new_status: str) -> Sprint:
        """Start (planning -> active) or complete (active -> completed) a sprint.

        A project has at most one active sprint. Completing a sprint stores its
        final completion and velocity (completed points) from its work items.
        """
        sprint = await self.sprint_repo.find_by_id(sprint_id)
        if not sprint:
            raise SprintNotFound(sprint_id)
        current = sprint.get("status") or "planning"
        if NEXT_STATUS.get(current) != new_status:
            raise SprintStatusConflict(f"A {current} sprint cannot be moved to {new_status}.")

        now = datetime.now(timezone.utc).isoformat()
        changes = {"status": new_status, "updated_at": now}
        if new_status == "active":
            running = await self.sprint_repo.find_active(sprint["project_id"])
            if running and running.get("id") != sprint_id:
                raise SprintStatusConflict(
                    f"Sprint {running.get('name') or running.get('id')} is already active in this project. Complete it first."
                )
            changes["started_at"] = now
        else:
            health = await self.calculate_sprint_health(sprint_id)
            changes["completion_pct"] = health.get("completion_pct", 0.0)
            changes["velocity"] = health.get("completed_points", 0)
            changes["completed_at"] = now

        # Conditional on the status read above, so two clicks cannot both apply.
        try:
            updated = await self.sprint_repo.update_one(
                {"id": sprint_id, "status": sprint.get("status")}, {"$set": changes}
            )
        except DuplicateKeyError:  # another sprint was started after the check above
            raise SprintStatusConflict("Another sprint is already active in this project. Complete it first.")
        if not updated:
            raise SprintStatusConflict("The sprint changed meanwhile. Reload and try again.")
        return Sprint(**{**sprint, **changes})

    async def live_completion_pct(self, sprint_id: str) -> Optional[float]:
        """Completion from the sprint's work items now (the stored figure is
        only final once the sprint is completed)."""
        health = await self.calculate_sprint_health(sprint_id)
        return None if "error" in health else float(health["completion_pct"])

    async def get_project_sprints(self, project_id: str) -> list[Sprint]:
        """Get all sprints in a project."""
        sprints = await self.sprint_repo.find_by_project(project_id)
        return [Sprint(**s) for s in sprints]

    async def calculate_sprint_health(self, sprint_id: str) -> dict:
        """
        Calculate sprint health: Plan vs Reality.
        
        This is the core "Plan vs Reality" intelligence loop.
        Returns objective metrics about sprint progress.
        """
        sprint = await self.get_sprint(sprint_id)
        if not sprint:
            return {"error": "Sprint not found"}

        work_items, blocked = await sprint_work(self.story_repo, self.task_repo, sprint_id)

        total_stories = len(work_items)
        total_points = work_points(work_items)

        completed_stories = [item for item in work_items if item.get("status") == "done"]
        completed_points = work_points(completed_stories)

        in_progress = [item for item in work_items if item.get("status") == "in_progress"]
        
        completion_pct = (
            (completed_points / total_points * 100) if total_points > 0 else 0
        )

        # Risk assessment (Layer 5 Intelligence - rule-based)
        risk_score = 0
        risk_factors = []

        if completion_pct < 30 and sprint.status == "active":
            risk_score += 25
            risk_factors.append("Low completion percentage")

        if len(blocked) > 0:
            risk_score += 15 * len(blocked)
            risk_factors.append(f"{len(blocked)} stories blocked")

        if len(in_progress) > 5:
            risk_score += 10
            risk_factors.append("Too many stories in progress simultaneously")

        risk_level = "LOW"
        if risk_score > 70:
            risk_level = "CRITICAL"
        elif risk_score > 50:
            risk_level = "HIGH"
        elif risk_score > 30:
            risk_level = "MEDIUM"

        return {
            "sprint_id": sprint_id,
            "sprint_name": sprint.name,
            "status": sprint.status,
            "total_stories": total_stories,
            "total_points": total_points,
            "completed_stories": len(completed_stories),
            "completed_points": completed_points,
            "completion_pct": round(completion_pct, 2),
            "in_progress": len(in_progress),
            "blocked": len(blocked),
            "risk_score": risk_score,
            "risk_level": risk_level,
            "risk_factors": risk_factors,
        }

    async def update_sprint_status(self, sprint_id: str, status: str) -> bool:
        """Update sprint status (planning|active|completed)."""
        return await self.sprint_repo.update({"id": sprint_id}, {"status": status})
