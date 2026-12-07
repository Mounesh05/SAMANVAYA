import pytest

from intelligence.contribution_credit import ROLE_AREAS, calculate_contribution_credit, combine_evidence_and_reviews

NOTHING = {"done": 0, "available": 0}


def measure(done, available):
    return {"done": done, "available": available}


def test_every_role_has_100_points_and_a_core_area():
    for role, areas in ROLE_AREAS.items():
        assert sum(weight for _, weight, _, _ in areas.values()) == 100, role
        assert any(floor for *_, floor in areas.values()), role


@pytest.mark.parametrize("role", sorted(ROLE_AREAS))
def test_every_role_can_reach_full_marks_and_duplicated_effort_adds_nothing(role):
    full = {key: measure(50, 50) for key in ROLE_AREAS[role]}
    assert calculate_contribution_credit(role, full)["score"] == 100
    assert calculate_contribution_credit(role, {key: measure(500, 500) for key in full})["score"] == 100


def test_quiet_quarter_is_not_a_penalty():
    credit = calculate_contribution_credit("DEVOPS", {"delivery": measure(6, 12), "incidents": NOTHING, "release_decisions": NOTHING})
    assert credit["score"] == 50  # delivery alone carries the score
    assert [a["status"] for a in credit["areas"]] == ["scored", "nothing_to_do", "nothing_to_do"]


def test_core_work_has_a_floor_so_one_small_task_is_not_full_marks():
    credit = calculate_contribution_credit("DEVELOPER", {"delivery": measure(1, 1), "reviewed_code": NOTHING, "code_reviews": NOTHING})
    assert credit["score"] == 25 and credit["confidence"] == "low"


def test_ignoring_available_work_costs_points():
    credit = calculate_contribution_credit("QA", {"sign_offs": measure(0, 6), "testing": measure(15, 15), "delivery": NOTHING})
    assert credit["components"]["sign_offs"] == 0 and credit["score"] == 50


def test_unreadable_evidence_is_reported_not_scored_as_zero():
    credit = calculate_contribution_credit("DEVELOPER", {"delivery": measure(12, 12), "reviewed_code": measure(8, 8), "code_reviews": None})
    assert credit["score"] == 100 and credit["missing_evidence"] == ["code_reviews"] and credit["confidence"] == "medium"


def test_evidence_is_90_points_and_reviewers_10():
    objective = {"score": 80, "components": {}}
    pending = combine_evidence_and_reviews(objective)
    assert pending["score"] == 72 and pending["components"]["reviewer_points"] is None
    full = combine_evidence_and_reviews(objective, human_score=50)
    assert full["score"] == 77 and full["components"]["evidence_points"] == 72
    assert combine_evidence_and_reviews({"score": 100}, human_score=100)["score"] == 100


def test_ai_explanation_lists_follow_the_numbers_not_the_model():
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from agents.performance_agent import PerformanceEvaluationAgent
    agent = PerformanceEvaluationAgent.__new__(PerformanceEvaluationAgent)
    # The model claims a strength the numbers contradict; it must not reach the record.
    agent.llm = MagicMock(ainvoke=AsyncMock(return_value='{"strengths": ["Great reviewer"], "recommendations": ["r"], "summary": "s"}'))
    credit = calculate_contribution_credit("DEVELOPER", {"delivery": measure(12, 12), "reviewed_code": measure(1, 8), "code_reviews": None})
    out = asyncio.run(agent.explain_credit(credit))
    assert out["strengths"] == ["Accepted tasks: 45 of 45 points"]
    assert out["weaknesses"] == ["Merged work approved by a teammate: 3.75 of 30 points"]  # reviews: not measured
    assert (out["recommendations"], out["summary"]) == (["r"], "s")
    assert "Teammates' pull requests reviewed: not measured" in agent.llm.ainvoke.call_args.args[0]
    agent.llm.ainvoke = AsyncMock(side_effect=TimeoutError)
    assert asyncio.run(agent.explain_credit(credit)) is None  # Ollama down -> evidence-only credit


EMPTY = {"delivery": NOTHING, "reviewed_code": NOTHING, "code_reviews": NOTHING}


def test_no_recorded_work_withholds_the_score_and_stays_withheld_after_storage():
    from domain.models.developer_performance import ContributionCredit
    credit = combine_evidence_and_reviews(calculate_contribution_credit("DEVELOPER", EMPTY), human_score=100)
    assert (credit["status"], credit["score"], credit["components"]["reviewer_points"]) == ("insufficient_evidence", 0, None)
    stored = ContributionCredit(**credit).model_dump()  # what is saved in developer_performances
    # feedback_assignment_service.apply_to_record re-blends the stored credit when reviews arrive
    reblended = combine_evidence_and_reviews({**stored, "score": stored["components"]["objective_score"]}, human_score=100)
    assert reblended["status"] == "insufficient_evidence" and reblended["score"] == 0
