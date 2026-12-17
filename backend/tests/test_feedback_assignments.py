"""Lead assigns a reviewer, reviewer rates, the engineer's contribution credit picks it up."""

import pytest
from fastapi import HTTPException

from core import database

pytestmark = pytest.mark.anyio


@pytest.fixture
async def org(mock_db, monkeypatch):
    monkeypatch.setattr(database, "get_db", lambda: mock_db)
    people = (("D", "DEVELOPER", "O", ["P"]), ("L", "LEAD", "O", ["P"]), ("Q", "QA", "O", ["P"]),
              ("Q2", "QA", "O", ["OTHER"]), ("X", "LEAD", "O2", ["P"]), ("D2", "DEVELOPER", "O", ["P"]),
              ("H", "HR", "O", []))
    await mock_db.users.insert_many([{"employee_id": k, "name": k, "role": r, "org_id": o, "project_ids": p,
                                      "is_active": True, "designation": "HR_MANAGER" if r == "HR" else None}
                                     for k, r, o, p in people])
    await mock_db.projects.insert_many([{"id": "P", "org_id": "O"}, {"id": "OTHER", "org_id": "O"}])
    await mock_db.developer_performances.insert_one({"developer_id": "D", "period_label": "2026-Q3", "final_score": 60,
        "contribution_credit": {"score": 60, "components": {"objective_score": 60}, "methodology_version": "v"}})
    return mock_db


def svc():
    from domain.services.feedback_assignment_service import FeedbackAssignmentService
    return FeedbackAssignmentService()


def create(reviewer="Q", employee="D"):
    from domain.services.feedback_assignment_service import FeedbackAssignmentCreate
    return FeedbackAssignmentCreate(employee_id=employee, reviewer_id=reviewer, period="2026-Q3")


def ratings(*values):
    from domain.services.feedback_assignment_service import FeedbackReviewSubmit, TECHNICAL_DIMENSIONS
    return FeedbackReviewSubmit(ratings=[{"dimension": d, "rating": v} for d, v in zip(TECHNICAL_DIMENSIONS, values)])


async def test_review_flows_into_the_contribution_credit(org):
    row = await svc().create(create(), {"employee_id": "L"})
    assert [a["id"] for a in await svc().mine({"employee_id": "Q"})] == [row["id"]]
    await svc().submit(row["id"], ratings(5, 5, 5, None), {"employee_id": "Q"})  # None = not observed
    record = await org.developer_performances.find_one({"developer_id": "D"})
    # 90 + 10: evidence 60/100 -> 54 of 90 points, reviewers 100/100 -> 10 of 10 points.
    assert record["final_score"] == 64
    parts = record["contribution_credit"]["components"]
    assert (parts["evidence_points"], parts["reviewer_points"], parts["human_score"]) == (54, 10, 100)
    await svc().cancel(row["id"], {"employee_id": "L"})
    after = await org.developer_performances.find_one({"developer_id": "D"})
    # No reviews left: the reviewer part is pending and evidence is not scaled up to fill it.
    assert after["final_score"] == 54 and after["contribution_credit"]["components"]["reviewer_points"] is None


async def test_only_scoped_managers_assign_and_only_the_reviewer_submits(org):
    for actor in ("Q", "X"):  # a QA cannot assign; a Lead from another organisation cannot see D
        with pytest.raises(HTTPException):
            await svc().create(create(), {"employee_id": actor})
    for reviewer in ("D", "Q2"):  # no self review; reviewer must share a project with D
        with pytest.raises(HTTPException):
            await svc().create(create(reviewer), {"employee_id": "L"})
    row = await svc().create(create(), {"employee_id": "L"})
    with pytest.raises(HTTPException) as duplicate:
        await svc().create(create(), {"employee_id": "L"})
    assert duplicate.value.status_code == 409
    with pytest.raises(HTTPException) as other:
        await svc().submit(row["id"], ratings(4, 4, 4, 4), {"employee_id": "L"})
    assert other.value.status_code == 404
    with pytest.raises(ValueError):
        ratings(None, None, None, None)  # all "not observed" is not a review


def hr_ratings(*values):
    from domain.services.feedback_assignment_service import FeedbackReviewSubmit, HR_DIMENSIONS
    return FeedbackReviewSubmit(ratings=[{"dimension": d, "rating": v} for d, v in zip(HR_DIMENSIONS, values)])


async def test_hr_rates_any_engineer_and_roles_follow_the_universal_weights(org):
    from domain.services.feedback_assignment_service import HRReviewStart
    peer = await svc().create(create("D2"), {"employee_id": "L"})  # developers review peers on their project
    await svc().submit(peer["id"], ratings(5, 5, 5, 5), {"employee_id": "D2"})
    other = await svc().create(create("Q"), {"employee_id": "L"})
    await svc().submit(other["id"], ratings(5, 5, 5, 5), {"employee_id": "Q"})
    hr = await svc().start_hr_review(HRReviewStart(employee_id="D", period="2026-Q3"), {"employee_id": "H"})
    assert hr["dimensions"][0] == "professional_conduct"
    again = await svc().start_hr_review(HRReviewStart(employee_id="D", period="2026-Q3"), {"employee_id": "H"})
    assert again["id"] == hr["id"]  # reopening the form never duplicates it
    await svc().submit(hr["id"], hr_ratings(1, 1, 1, 1), {"employee_id": "H"})
    record = await org.developer_performances.find_one({"developer_id": "D"})
    # Peer (0.10) and QA (0.15) rate 100, HR (0.20) rates 1 -> 0: (10 + 15) / 0.45 = 55.56
    # -> 5.56 of 10 points; evidence 54 of 90.
    assert record["contribution_credit"]["components"]["human_score"] == 55.56
    assert record["final_score"] == 59.56
    with pytest.raises(HTTPException):
        await svc().start_hr_review(HRReviewStart(employee_id="D", period="2026-Q3"), {"employee_id": "L"})


async def test_reviewer_list_matches_the_assignment_rules(org):
    names = {p["employee_id"] for p in await svc().eligible_reviewers("D", {"employee_id": "L"})}
    assert names == {"L", "Q", "D2", "H"}  # not D itself, not Q2 (other project), not X (other organisation)


async def test_feedback_can_be_corrected_for_24_hours_then_is_final(org):
    from datetime import datetime, timedelta, timezone
    row = await svc().create(create(), {"employee_id": "L"})
    first = await svc().submit(row["id"], ratings(3, 3, 3, 3), {"employee_id": "Q"})
    fixed = await svc().submit(row["id"], ratings(4, 4, 4, 4), {"employee_id": "Q"})
    assert fixed["editable"] and fixed["review"]["revision"] == 2 and len(fixed["history"]) == 1
    # Corrections do not extend the window (Mongo keeps milliseconds only).
    assert abs(fixed["locks_at"] - first["locks_at"]) < timedelta(seconds=1)
    old = datetime.now(timezone.utc) - timedelta(hours=25)
    await org.feedback_assignments.update_one({"id": row["id"]}, {"$set": {"review.first_submitted_at": old}})
    assert (await svc().mine({"employee_id": "Q"}))[0]["editable"] is False
    with pytest.raises(HTTPException) as locked:
        await svc().submit(row["id"], ratings(5, 5, 5, 5), {"employee_id": "Q"})
    assert locked.value.status_code == 409 and "final" in locked.value.detail


async def test_a_lead_cannot_manage_their_own_reviews(org):
    await org.users.insert_one({"employee_id": "M", "name": "M", "role": "PM", "org_id": "O", "project_ids": ["P"],
                                "is_active": True})
    row = await svc().create(create("Q", "L"), {"employee_id": "M"})  # the PM can
    me = {"employee_id": "L"}
    for attempt in (svc().create(create("D", "L"), me), svc().eligible_reviewers("L", me),
                    svc().for_employee("L", "2026-Q3", me), svc().cancel(row["id"], me)):
        with pytest.raises(HTTPException) as refused:
            await attempt
        assert refused.value.status_code == 403
    assert (await org.feedback_assignments.find_one({"id": row["id"]}))["status"] == "PENDING"
