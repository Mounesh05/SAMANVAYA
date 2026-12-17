"""
One-off fix: give finished tasks the time they were finished.

Delivery credit counts a task in the period it was completed (`tasks.completed_at`).
Tasks finished before the workflow recorded that field have none, so they count in
no period. The real finish time is the latest transition to "done" in `transitions`.

Run from the backend folder:

    python -m scripts.backfill_task_completed_at           # review only (dry run)
    python -m scripts.backfill_task_completed_at --apply   # apply after confirming

Only tasks with status "done" and no completed_at change, and only from a recorded
transition (never a guess). Tasks without one are listed and left alone.
One audit entry is written per task.
"""

import asyncio
import sys
from datetime import datetime, timezone
from typing import List, Tuple

MISSING = {"$in": [None, ""]}


async def plan(db) -> Tuple[List[dict], List[dict]]:
    """(tasks with a recorded finish time, tasks without one)."""
    tasks = await db["tasks"].find({"status": "done", "completed_at": MISSING},
                                   {"_id": 0, "id": 1, "title": 1, "assignee_id": 1}).to_list(length=None)
    found, unknown = [], []
    for task in tasks:
        last = await db["transitions"].find_one({"item_id": task["id"], "item_type": "task", "to_status": "done"},
                                                {"_id": 0, "created_at": 1}, sort=[("created_at", -1)])
        (found if last and last.get("created_at") else unknown).append({**task, "completed_at": (last or {}).get("created_at")})
    return found, unknown


async def apply(db, found: List[dict]) -> int:
    changed = 0
    now = datetime.now(timezone.utc)
    for task in found:
        result = await db["tasks"].update_one({"id": task["id"], "status": "done", "completed_at": MISSING},
                                              {"$set": {"completed_at": task["completed_at"]}})
        if result.modified_count:
            changed += 1
            await db["audit_logs"].insert_one({
                "action": "TASK_UPDATED", "actor_id": "scripts.backfill_task_completed_at",
                "actor_name": "Task completion backfill", "resource_type": "task", "resource_id": task["id"],
                "details": {"field": "completed_at", "old": None, "new": task["completed_at"]},
                "ip_address": None, "user_agent": None, "success": True, "error_message": None,
                "timestamp": now.isoformat(), "date": now.strftime("%Y-%m-%d"),
            })
    return changed


async def main(argv) -> int:
    from motor.motor_asyncio import AsyncIOMotorClient

    from core.config import settings

    client = AsyncIOMotorClient(settings.MONGO_URI)
    try:
        db = client[settings.DB_NAME]
        found, unknown = await plan(db)
        print(f"Database: {settings.DB_NAME}\n{len(found)} finished tasks get their recorded finish time:")
        for t in found:
            print(f"  {t['id']:<16} {t.get('assignee_id') or '-':<14} {t['completed_at']}  {t.get('title', '')}")
        if unknown:
            print(f"\n{len(unknown)} finished tasks have no recorded finish and are left alone:")
            for t in unknown:
                print(f"  {t['id']:<16} {t.get('assignee_id') or '-':<14} {t.get('title', '')}")
        if "--apply" not in argv or not found:
            print("\nDry run only. Re-run with --apply to make these changes." if found else "\nNothing to do.")
            return 0
        if input("\nApply? (y/n): ").strip().lower() != "y":
            print("Cancelled. Nothing was changed.")
            return 1
        print(f"Updated {await apply(db, found)} tasks.")
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
