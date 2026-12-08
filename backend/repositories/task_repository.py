"""
Task repository with project and assignee queries.
"""

from .base import BaseRepository
from core.database import col


class TaskRepository(BaseRepository):
    def __init__(self):
        super().__init__(col("tasks"))

    async def find_by_project(self, project_id: str) -> list:
        """Find all tasks in a project."""
        return await self.find_all({"project_id": project_id})

    async def find_by_sprint(self, sprint_id: str) -> list:
        """Find all tasks in a sprint."""
        return await self.find_all({"sprint_id": sprint_id})

    async def find_blocked_by_stories(self, story_ids: list) -> list:
        """Blocked tasks of these stories, whether or not the task carries a sprint ID."""
        return await self.find_all({"story_id": {"$in": story_ids}, "status": "blocked"})

    async def find_by_assignee(self, assignee_id: str, scope: dict | None = None) -> list:
        """Find all tasks assigned to a user, optionally within a project scope."""
        return await self.find_all({"assignee_id": assignee_id, **(scope or {})})

    async def find_by_assignee_and_date(self, assignee_id: str, start_date, end_date) -> list:
        """Tasks finished in [start, end), plus still-open tasks created before the end.

        Dates are stored as ISO strings, so compare strings (a datetime never matches a string in Mongo).
        """
        start, end = (d.isoformat() if hasattr(d, "isoformat") else d for d in (start_date, end_date))
        return await self.find_all({
            "assignee_id": assignee_id,
            "$or": [
                {"completed_at": {"$gte": start, "$lt": end}},
                {"completed_at": None, "status": {"$ne": "done"}, "created_at": {"$lt": end}},
            ],
        })

    async def find_by_sprint_and_assignee(self, sprint_id: str, assignee_id: str) -> list:
        """Find tasks assigned to a developer in a sprint."""
        return await self.find_all({"sprint_id": sprint_id, "assignee_id": assignee_id})

    async def find_by_story(self, story_id: str) -> list:
        """Find all tasks belonging to a story."""
        return await self.find_all({"story_id": story_id})

    async def find_by_id(self, task_id: str):
        """Find task by ID."""
        return await self.find_one({"id": task_id})
    
    async def find_by_number(self, project_id: str, task_number: int):
        """
        Find task by number within a project.
        Assumes task IDs follow format: TASK-{number}
        """
        task_id = f"TASK-{task_number}"
        return await self.find_one({"id": task_id, "project_id": project_id})
