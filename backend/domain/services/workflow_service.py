"""
Workflow Service — enforces status transitions for tasks and stories.
Records transition history for audit trail.
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from pymongo.errors import DuplicateKeyError

from domain.models.workflow import (
    WORKFLOWS, StatusTransition
)
from repositories.task_repository import TaskRepository
from repositories.story_repository import StoryRepository
from repositories.activity_repository import ActivityRepository
from core.database import col

logger = logging.getLogger(__name__)


class WorkflowService:
    """Enforces valid status transitions and records history."""
    
    def __init__(self):
        self.task_repo = TaskRepository()
        self.story_repo = StoryRepository()
        self.activity_repo = ActivityRepository()
        self.transition_col = col("transitions")
    
    def get_allowed_transitions(
        self, current_status: str, workflow_type: str = "task"
    ) -> list[str]:
        """
        Get list of valid next statuses from current status.
        
        Args:
            current_status: Current item status
            workflow_type: "task" or "story"
        
        Returns:
            List of allowed target statuses
        """
        workflow = WORKFLOWS.get(workflow_type, {})
        return workflow.get(current_status, [])
    
    def validate_transition(
        self, current_status: str, new_status: str, workflow_type: str = "task"
    ) -> bool:
        """Check if a status transition is allowed."""
        allowed = self.get_allowed_transitions(current_status, workflow_type)
        return new_status in allowed
    
    async def transition_task(
        self,
        task_id: str,
        new_status: str,
        user_id: str,
        user_name: str,
        reason: Optional[str] = None,
    ) -> dict:
        """
        Execute a validated status transition on a task.

        Raises ValueError if the transition is invalid or the task changed meanwhile.
        Returns the updated task.
        """
        now = datetime.now(timezone.utc).isoformat()
        task = await self._transition(
            self.task_repo, "task", task_id, new_status, user_id, user_name, reason, now,
            {"blocked_since": now if new_status == "blocked" else None,
             # Delivery credit is counted in the period a task was finished; reopening clears it.
             "completed_at": now if new_status == "done" else None},
        )

        if new_status == "done":
            # Durable: recorded before returning; any API worker's score_refresh_queue runs it.
            # The person who signed it off earns credit too ("github" is automation, not a person).
            from domain.services.score_refresh_queue import enqueue
            for person in {task.get("assignee_id"), user_id} - {None, "", "github"}:
                try:
                    await enqueue(person)
                except Exception:  # the transition stands; the next Done or a manual evaluation recomputes
                    logger.exception("Could not queue a score refresh for %s", person)

        return task

    async def transition_story(
        self,
        story_id: str,
        new_status: str,
        user_id: str,
        user_name: str,
        reason: Optional[str] = None,
    ) -> dict:
        """
        Execute a validated status transition on a story.

        Raises ValueError if the transition is invalid or the story changed meanwhile.
        Returns the updated story.
        """
        return await self._transition(
            self.story_repo, "story", story_id, new_status, user_id, user_name, reason,
            datetime.now(timezone.utc).isoformat(), {},
        )

    async def _transition(self, repo, item_type, item_id, new_status, user_id, user_name, reason, now, extra) -> dict:
        """Store the new status and its history entry in one write to the item.

        The entry is then copied to the transitions and activities collections.
        If that copy fails, the entry stays on the item and recover_history()
        copies it later, so no status change is left without its history.
        """
        item = await repo.find_one({"id": item_id})
        if not item:
            raise ValueError(f"{item_type.capitalize()} {item_id} not found")

        current_status = item.get("status", "todo")
        if not self.validate_transition(current_status, new_status, item_type):
            allowed = self.get_allowed_transitions(current_status, item_type)
            raise ValueError(
                f"Cannot transition from '{current_status}' to '{new_status}'. "
                f"Allowed: {allowed}"
            )

        transition = StatusTransition(
            id=f"TR-{uuid.uuid4().hex.upper()}",
            item_id=item_id,
            item_type=item_type,
            from_status=current_status,
            to_status=new_status,
            changed_by=user_id,
            changed_by_name=user_name,
            reason=reason,
            created_at=now,
        ).model_dump()
        waiting = [*(item.pop("pending_history", None) or []),
                   {"project_id": item.get("project_id"), "transition": transition}]
        state = {"status": new_status, "last_transition_id": transition["id"], **extra}
        # Conditional on what was read above, so two simultaneous changes cannot both apply.
        changed = await repo.update({
            "id": item_id, "project_id": item.get("project_id"), "status": item.get("status"),
            "last_transition_id": item.get("last_transition_id"),
        }, {**state, "pending_history": waiting})
        if not changed:
            raise ValueError(f"{item_type.capitalize()} state changed. Refresh before retrying the transition.")

        try:
            await self._write_history(repo, item_id, transition["id"], waiting)
        except Exception:  # the change stands; its history is stored on the item until recovery copies it
            logger.exception("History of %s %s will be completed by recovery", item_type, item_id)
        return {**item, **state}

    async def _write_history(self, repo, item_id: str, last_transition_id: str, waiting: list) -> None:
        """Copy waiting entries to the history collections, then clear them. Safe to repeat."""
        for entry in waiting:
            move = entry["transition"]
            activity = {
                "id": f"ACT-{move['id'][3:]}",
                "event_type": "status_changed",
                "project_id": entry["project_id"],
                "item_type": move["item_type"],
                "item_id": move["item_id"],
                "actor_id": move["changed_by"],
                "actor_name": move["changed_by_name"],
                "summary": f"{move['changed_by_name']} moved {move['item_type']} {move['item_id']} "
                           f"from {move['from_status']} to {move['to_status']}",
                "details": {key: move[key] for key in ("from_status", "to_status", "reason")},
                "created_at": move["created_at"],
            }
            for collection, doc in ((self.transition_col, move), (self.activity_repo.col, activity)):
                try:  # _id is always unique, so a repeated copy cannot add a second entry
                    await collection.update_one({"_id": doc["id"]}, {"$setOnInsert": doc}, upsert=True)
                except DuplicateKeyError:
                    pass
        # A newer transition carries these entries too and clears them itself.
        await repo.update_one({"id": item_id, "last_transition_id": last_transition_id},
                              {"$unset": {"pending_history": ""}})

    async def ensure_indexes(self) -> None:
        """Keeps the frequent recover_history() check from scanning every item."""
        for repo in (self.task_repo, self.story_repo):
            await repo.col.create_index("pending_history", sparse=True)

    async def recover_history(self) -> int:
        """Copy history entries left on their items by an interrupted transition."""
        recovered = 0
        for repo in (self.task_repo, self.story_repo):
            for item in await repo.find_all({"pending_history": {"$exists": True}}):
                await self._write_history(repo, item["id"], item["last_transition_id"], item["pending_history"])
                recovered += 1
        return recovered

    async def get_transition_history(
        self, item_id: str, item_type: str = "task"
    ) -> list[dict]:
        """Get all transitions for an item, ordered chronologically."""
        cursor = (
            self.transition_col.find(
                {"item_id": item_id, "item_type": item_type}, {"_id": 0}
            )
            .sort("created_at", 1)
        )
        return [doc async for doc in cursor]
