"""Reviewer feedback for an engineer's quarter: a Lead/PM assigns, the reviewer rates, the credit updates.

Ratings are the 10-point reviewer part of the 90 + 10 contribution credit (see intelligence.contribution_credit).
"""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator

from core.database import col
from core.permissions import Permission, get_user_permissions
from domain.services.performance_human_service import _assigned, _current
from intelligence.performance_human import PEER_REVIEW_WEIGHT, UNIVERSAL_ROLE_WEIGHTS, anchor_score

PERIOD_PATTERN = r"^\d{4}-Q[1-4]$"
SUBJECT_ROLES = {"DEVELOPER", "LEAD", "QA", "DEVOPS"}
ASSIGNER_ROLES = {"LEAD", "PM"}
TECHNICAL_DIMENSIONS = ("communication", "collaboration", "follow_through", "mentoring")
HR_DIMENSIONS = ("professional_conduct", "workplace_ethics", "policy_compliance", "workplace_accountability")
REVIEWER_ROLES = {"DEVELOPER", "LEAD", "PM", "QA", "DEVOPS", "HR"}


def dimensions_for(role: str):
    return HR_DIMENSIONS if role == "HR" else TECHNICAL_DIMENSIONS


class FeedbackAssignmentCreate(BaseModel):
    employee_id: str = Field(..., min_length=1, max_length=100)
    reviewer_id: str = Field(..., min_length=1, max_length=100)
    period: str = Field(..., pattern=PERIOD_PATTERN)


class HRReviewStart(BaseModel):
    employee_id: str = Field(..., min_length=1, max_length=100)
    period: str = Field(..., pattern=PERIOD_PATTERN)


class DimensionRating(BaseModel):
    dimension: str
    rating: Optional[int] = Field(None, ge=1, le=5)  # None means "not observed"
    comment: str = Field("", max_length=2000)


class FeedbackReviewSubmit(BaseModel):
    ratings: list[DimensionRating] = Field(..., min_length=1, max_length=9)
    summary: str = Field("", max_length=4000)

    @field_validator("ratings")
    @classmethod
    def unique_dimensions(cls, ratings):
        if len({r.dimension for r in ratings}) != len(ratings):
            raise ValueError("Rate each dimension once")
        if all(r.rating is None for r in ratings):
            raise ValueError("Rate at least one dimension, or decline the assignment instead")
        return ratings


def review_score(review) -> Optional[float]:
    """0-100 from a review's 1-5 ratings on the universal anchors; None when nothing was observed."""
    ratings = [anchor_score(r["rating"]) for r in (review or {}).get("ratings", []) if r.get("rating") is not None]
    return round(sum(ratings) / len(ratings), 2) if ratings else None


def _mean(values):
    return sum(values) / len(values) if values else None


async def human_score(org_id: Optional[str], employee_id: str, period: str) -> tuple[Optional[float], int]:
    """Reviewer score (0-100) for the engineer's period, and how many reviews counted.

    Universal human-score policy: reviews are averaged within each reviewer role, then
    roles are weighted (LEAD 0.35, PM 0.20, HR 0.20, QA 0.15, DEVOPS 0.10, developer peers
    0.10) and renormalised over the roles that submitted, so several reviewers in one role
    never outweigh another role.
    """
    query = {"employee_id": employee_id, "period": period, "status": "SUBMITTED"}
    if org_id:
        query["org_id"] = org_id
    rows = await col("feedback_assignments").find(query, {"_id": 0, "review": 1, "reviewer_role": 1}).to_list(200)
    scored = [(r.get("reviewer_role"), review_score(r.get("review"))) for r in rows]
    scored = [(role, value) for role, value in scored if value is not None]
    weights = {**{k: float(v) for k, v in UNIVERSAL_ROLE_WEIGHTS.items()}, "DEVELOPER": float(PEER_REVIEW_WEIGHT)}
    by_role = {}
    for role, value in scored:
        if role in weights:
            by_role.setdefault(role, []).append(value)
    total = sum(weights[role] for role in by_role)
    if not total:
        return None, 0
    score = sum(weights[role] * _mean(values) for role, values in by_role.items()) / total
    return round(score, 2), sum(len(values) for values in by_role.values())


async def apply_to_record(org_id, employee_id, period):
    """Re-blend the stored credit with the current human score; no evidence is re-collected."""
    from intelligence.contribution_credit import combine_evidence_and_reviews
    from agents.performance_agent import PerformanceEvaluationAgent
    record = await col("developer_performances").find_one({"developer_id": employee_id, "period_label": period})
    credit = (record or {}).get("contribution_credit")
    if not credit or "objective_score" not in (credit.get("components") or {}):
        return  # Not calculated yet: the next recalculation picks the reviews up.
    score, count = await human_score(org_id, employee_id, period)
    objective = {**credit, "score": credit["components"]["objective_score"]}
    updated = combine_evidence_and_reviews(objective, human_score=score)
    if str(credit.get("methodology_version")).startswith("contribution-v4"):
        updated["methodology_version"] = credit["methodology_version"]  # same 90/10 split, older evidence rules
    history = list(record.get("credit_history") or []) + [{"score": updated["score"],
        "methodology_version": updated["methodology_version"], "recorded_at": datetime.now(timezone.utc).isoformat(),
        "reason": "reviewer_feedback"}]
    await col("developer_performances").update_one({"_id": record["_id"]}, {"$set": {
        "contribution_credit": updated, "final_score": updated["score"], "credit_history": history,
        "grade": PerformanceEvaluationAgent.determine_grade(updated["score"])
        if updated["status"] == "scored" else "N/A",
        "role_evaluation.average_score": score or 0, "role_evaluation.contribution": (score or 0) / 10,
        "human_review_count": count, "updated_at": datetime.now(timezone.utc)}})


CORRECTION_WINDOW = timedelta(hours=24)


def _utc(value):
    # Mongo hands back naive UTC datetimes.
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def locks_at(review):
    """Submitted feedback can be corrected for 24 hours after the first submission, then it is final."""
    first = _utc((review or {}).get("first_submitted_at") or (review or {}).get("submitted_at"))
    return first + CORRECTION_WINDOW if first else None


def _public(row):
    row = {k: v for k, v in row.items() if k != "_id"}
    row["review_score"] = review_score(row.get("review"))
    lock = locks_at(row.get("review"))
    row["locks_at"] = lock
    row["editable"] = row.get("status") != "CANCELLED" and (lock is None or datetime.now(timezone.utc) < lock)
    return row


class FeedbackAssignmentService:
    async def _projects(self, current):
        return await col("projects").find({"org_id": current["org_id"]}, {"_id": 0, "id": 1, "team_id": 1}).to_list(1000)

    async def _manages(self, current, subject):
        """A Lead/PM manages an engineer when they share a project in the same organisation.
        Never themselves: a Lead can't pick, read or cancel the reviews behind their own score."""
        if current.get("role") not in ASSIGNER_ROLES or current["employee_id"] == subject["employee_id"]:
            return False
        return any(_assigned(current, p) and _assigned(subject, p) for p in await self._projects(current))

    async def _subject(self, current, employee_id):
        subject = await col("users").find_one({"employee_id": employee_id, "org_id": current["org_id"]}, {"_id": 0})
        if not subject or subject.get("is_active") is False or subject.get("role") not in SUBJECT_ROLES:
            raise HTTPException(404, "Engineer not found in your organisation")
        return subject

    async def create(self, body: FeedbackAssignmentCreate, actor):
        current = await _current(actor)
        subject = await self._subject(current, body.employee_id)
        if not await self._manages(current, subject):
            raise HTTPException(403, "Only another Lead or PM who shares a project with this engineer can request feedback")
        reviewer = await col("users").find_one({"employee_id": body.reviewer_id, "org_id": current["org_id"]}, {"_id": 0})
        problem = self._ineligible(reviewer, subject, await self._projects(current))
        if problem:
            raise HTTPException(422, problem)
        return await self._open(current, subject, reviewer, body.period)

    @staticmethod
    def _ineligible(reviewer, subject, projects):
        """Why this person cannot review the engineer, or None when they can."""
        role = (reviewer or {}).get("role")
        if not reviewer or reviewer.get("is_active") is False or role not in REVIEWER_ROLES:
            return "Reviewer must be an active colleague (Developer, Lead, PM, QA, DevOps or HR) in your organisation"
        if reviewer["employee_id"] == subject["employee_id"]:
            return "An engineer cannot review themselves"
        if role == "HR":
            if Permission.SUBMIT_HR_PERFORMANCE_ASSESSMENT not in get_user_permissions(
                    role, reviewer.get("is_admin", False), reviewer.get("designation")):
                return "This HR colleague cannot submit performance assessments"
        elif not any(_assigned(reviewer, p) and _assigned(subject, p) for p in projects):
            return "Reviewer must work on a project with this engineer"
        return None

    async def eligible_reviewers(self, employee_id, actor):
        """The people a Lead/PM may ask about this engineer: same rules as create()."""
        current = await _current(actor)
        subject = await self._subject(current, employee_id)
        if not await self._manages(current, subject):
            raise HTTPException(403, "Only another Lead or PM who shares a project with this engineer can request feedback")
        projects = await self._projects(current)
        people = await col("users").find({"org_id": current["org_id"], "role": {"$in": sorted(REVIEWER_ROLES)}},
            {"_id": 0, "employee_id": 1, "name": 1, "role": 1, "is_active": 1, "is_admin": 1, "designation": 1,
             "project_ids": 1, "team_id": 1}).to_list(1000)
        return [{"employee_id": p["employee_id"], "name": p.get("name") or p["employee_id"], "role": p["role"]}
                for p in people if not self._ineligible(p, subject, projects)]

    async def start_hr_review(self, body: HRReviewStart, actor):
        """HR gives workplace feedback on any engineer in the organisation without waiting for a request."""
        current = await _current(actor)
        if current.get("role") != "HR" or Permission.SUBMIT_HR_PERFORMANCE_ASSESSMENT not in get_user_permissions(
                "HR", current.get("is_admin", False), current.get("designation")):
            raise HTTPException(403, "Only HR colleagues who submit performance assessments can give workplace feedback")
        subject = await self._subject(current, body.employee_id)
        existing = await col("feedback_assignments").find_one({"org_id": current["org_id"], "employee_id": subject["employee_id"],
            "period": body.period, "reviewer_id": current["employee_id"], "status": {"$ne": "CANCELLED"}})
        return _public(existing) if existing else await self._open(current, subject, current, body.period)

    async def _open(self, current, subject, reviewer, period):
        role = reviewer["role"]
        key = {"org_id": current["org_id"], "employee_id": subject["employee_id"], "period": period,
               "reviewer_id": reviewer["employee_id"], "status": {"$ne": "CANCELLED"}}
        if await col("feedback_assignments").find_one(key):
            raise HTTPException(409, "This reviewer is already assigned for this engineer and period")
        row = {"id": uuid.uuid4().hex, "org_id": current["org_id"], "employee_id": subject["employee_id"],
               "employee_name": subject.get("name") or subject["employee_id"], "period": period,
               "reviewer_id": reviewer["employee_id"], "reviewer_name": reviewer.get("name") or reviewer["employee_id"],
               "reviewer_role": role, "dimensions": list(dimensions_for(role)), "assigned_by": current["employee_id"],
               "assigned_by_name": current.get("name") or current["employee_id"], "status": "PENDING",
               "review": None, "history": [], "created_at": datetime.now(timezone.utc)}
        await col("feedback_assignments").insert_one(dict(row))
        return _public(row)

    async def mine(self, actor):
        current = await _current(actor)
        rows = await col("feedback_assignments").find({"org_id": current["org_id"], "reviewer_id": current["employee_id"],
            "status": {"$ne": "CANCELLED"}}).sort("created_at", -1).to_list(200)
        return [_public(r) for r in rows]

    async def for_employee(self, employee_id, period, actor):
        current = await _current(actor)
        subject = await self._subject(current, employee_id)
        if not await self._manages(current, subject):
            raise HTTPException(403, "Only another Lead or PM who shares a project with this engineer can see their reviews")
        rows = await col("feedback_assignments").find({"org_id": current["org_id"], "employee_id": employee_id,
            "period": period, "status": {"$ne": "CANCELLED"}}).sort("created_at", 1).to_list(200)
        return [_public(r) for r in rows]

    async def submit(self, assignment_id, body: FeedbackReviewSubmit, actor):
        current = await _current(actor)
        row = await col("feedback_assignments").find_one({"id": assignment_id, "org_id": current["org_id"]})
        if not row or row["reviewer_id"] != current["employee_id"]:
            raise HTTPException(404, "Assignment not found")
        if row["status"] == "CANCELLED":
            raise HTTPException(409, "This assignment was cancelled")
        if {r.dimension for r in body.ratings} != set(row["dimensions"]):
            raise HTTPException(422, "Rate exactly the assigned dimensions")
        now = datetime.now(timezone.utc)
        previous = row.get("review") or {}
        lock = locks_at(previous)
        if lock and now >= lock:
            raise HTTPException(409, f"This feedback was submitted on {_utc(previous.get('first_submitted_at') or previous['submitted_at']):%d %b %Y} "
                                     "and is now final. Ask the Lead or PM to cancel it and request a new review if it must change.")
        review = {**body.model_dump(), "submitted_at": now, "revision": (previous.get("revision") or 0) + 1,
                  "first_submitted_at": _utc(previous.get("first_submitted_at") or previous.get("submitted_at")) or now}
        history = row.get("history", []) + ([row["review"]] if row.get("review") else [])
        await col("feedback_assignments").update_one({"id": assignment_id}, {"$set": {
            "review": review, "history": history, "status": "SUBMITTED", "updated_at": now}})
        await apply_to_record(row["org_id"], row["employee_id"], row["period"])
        return _public({**row, "review": review, "history": history, "status": "SUBMITTED"})

    async def cancel(self, assignment_id, actor):
        current = await _current(actor)
        row = await col("feedback_assignments").find_one({"id": assignment_id, "org_id": current["org_id"]})
        if not row:
            raise HTTPException(404, "Assignment not found")
        subject = await self._subject(current, row["employee_id"])
        if not await self._manages(current, subject):
            raise HTTPException(403, "Only another Lead or PM who shares a project with this engineer can cancel")
        await col("feedback_assignments").update_one({"id": assignment_id}, {"$set": {
            "status": "CANCELLED", "cancelled_by": current["employee_id"], "updated_at": datetime.now(timezone.utc)}})
        if row["status"] == "SUBMITTED":
            await apply_to_record(row["org_id"], row["employee_id"], row["period"])
        return {"id": assignment_id, "status": "CANCELLED"}
