"""Durable score refresh: one job per employee in MongoDB, safe with several API workers.

A task reaching Done marks the assignee's job dirty. Any worker may claim it atomically; a completion
arriving mid-run marks it dirty again, so it runs once more. A worker that dies mid-run leaves a lease
that expires, and the job is reclaimed.
"""
import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from core.database import col

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=5)
POLL_SECONDS = 5
_wake = asyncio.Event()


def _jobs():
    return col("score_refresh_jobs")


async def ensure_indexes() -> None:
    await _jobs().create_index("employee_id", unique=True)
    await _jobs().create_index([("dirty", 1), ("lease_until", 1)])


async def enqueue(employee_id: Optional[str]) -> None:
    if not employee_id:
        return
    update = {"$set": {"dirty": True, "requested_at": datetime.now(timezone.utc)}}
    try:
        await _jobs().update_one({"employee_id": employee_id}, update, upsert=True)
    except DuplicateKeyError:  # another worker's upsert won the race; mark that document instead
        await _jobs().update_one({"employee_id": employee_id}, update)
    _wake.set()


async def claim(now: Optional[datetime] = None) -> Optional[dict]:
    now = now or datetime.now(timezone.utc)
    free = {"$or": [{"lease_until": None}, {"lease_until": {"$lte": now}}]}
    return await _jobs().find_one_and_update(
        # Dirty and not running, or running under a lease that expired (the worker died).
        {"$or": [{"dirty": True, **free}, {"claim": {"$ne": None}, "lease_until": {"$lte": now}}]},
        {"$set": {"dirty": False, "claim": uuid.uuid4().hex, "lease_until": now + LEASE}},
        sort=[("requested_at", 1)], return_document=ReturnDocument.AFTER)


async def release(job: dict) -> None:
    await _jobs().update_one({"_id": job["_id"], "claim": job["claim"]},
                             {"$set": {"claim": None, "lease_until": None}})


async def process_due_jobs() -> int:
    """Run every claimable job once; returns how many ran."""
    from domain.services.performance_service import refresh_score_after_done
    ran = 0
    while job := await claim():
        try:
            await refresh_score_after_done(job["employee_id"])
        finally:
            await release(job)
        ran += 1
    return ran


async def run_worker() -> None:
    from domain.services.workflow_service import WorkflowService
    workflow = WorkflowService()
    while True:
        try:
            await workflow.recover_history()  # scores are computed from the status history
        except Exception:
            logger.exception("Status history recovery failed")
        try:
            await process_due_jobs()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Score refresh worker pass failed")
        _wake.clear()
        try:
            await asyncio.wait_for(_wake.wait(), POLL_SECONDS)
        except asyncio.TimeoutError:
            pass
