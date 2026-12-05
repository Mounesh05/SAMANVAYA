from intelligence.contribution_credit import calculate_contribution_credit, combine_evidence_and_reviews, combine_hybrid_credit


def test_credit_is_deterministic_and_uses_observable_evidence():
    evidence = {
        "summary": {"total_commits": 3},
        "commits": [{"sha": "a"}],
        "tasks": [
            {"status": "done", "story_points": 3, "priority": "high"},
            {"status": "in_progress", "story_points": 8, "priority": "critical"},
        ],
        "pull_requests": [{"state": "merged"}],
        "code_reviews": [{"id": "review-1"}],
        "bugs": {"bugs_fixed_count": 1, "bugs_introduced_count": 0},
    }

    result = calculate_contribution_credit(evidence)

    assert result["methodology_version"] == "contribution-v1-objective"
    assert result["score"] == 24.25
    assert result["components"]["delivery"] == 7.5
    assert result["components"]["code_delivery"] == 9.5
    assert result["confidence"] == "high"
    assert result["is_advisory_only"] is True


def test_missing_sources_are_reported_instead_of_being_scored_as_success():
    result = calculate_contribution_credit(
        {
            "summary": {},
            "commits": [],
            "tasks": [],
            "pull_requests": [],
            "code_reviews": [],
            "bugs": {},
        }
    )

    assert result["score"] == 0
    assert result["confidence"] == "low"
    assert set(result["missing_evidence"]) == {
        "pull_requests",
        "code_reviews",
        "bug_tracking",
        "commits",
    }


def test_introduced_bugs_reduce_reliability_points():
    result = calculate_contribution_credit(
        {
            "summary": {},
            "commits": [{"sha": "a"}],
            "tasks": [{"status": "done", "story_points": 1}],
            "pull_requests": [{"state": "merged"}],
            "code_reviews": [],
            "bugs": {"bugs_fixed_count": 0, "bugs_introduced_count": 2},
        }
    )

    assert result["components"]["reliability"] == 0


def test_hybrid_credit_uses_ai_and_normalizes_missing_human_feedback():
    objective = {"score": 50, "components": {}, "missing_evidence": []}

    result = combine_hybrid_credit(objective, ai_score=72)

    assert result["score"] == 60.0
    assert result["components"]["objective_score"] == 50
    assert result["components"]["ai_score"] == 80
    assert result["components"]["human_score"] is None
    assert result["components"]["human_weight"] == 0


def test_hybrid_credit_includes_human_feedback_when_available():
    objective = {"score": 50, "components": {}, "missing_evidence": []}

    result = combine_hybrid_credit(objective, ai_score=72, human_score=100)

    assert result["score"] == 64.0
    assert result["components"]["human_score"] == 100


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
    agent.llm = MagicMock(ainvoke=AsyncMock(return_value='{"strengths": ["High reliability"], "recommendations": ["r"], "summary": "s"}'))
    credit = {"components": {"delivery": 30, "code_delivery": 3, "collaboration": 6, "reliability": 0, "impact": 5},
              "missing_evidence": ["bug_tracking"], "evidence_counts": {}}
    out = asyncio.run(agent.explain_credit(credit))
    assert out["strengths"] == ["Task delivery: 30 of 30 points"]
    assert out["weaknesses"] == ["Code delivery (merged PRs and commits): 3 of 30 points"]  # reliability: not measured
    assert (out["recommendations"], out["summary"]) == (["r"], "s")
    prompt = agent.llm.ainvoke.call_args.args[0]
    assert "Reliability (bugs fixed minus bugs introduced): 0 of 15 points, not measured" in prompt
    agent.llm.ainvoke = AsyncMock(side_effect=TimeoutError)
    assert asyncio.run(agent.explain_credit(credit)) is None  # Ollama down -> evidence-only credit


def test_no_delivery_evidence_withholds_score_even_with_reviews():
    credit = calculate_contribution_credit({"tasks": [], "pull_requests": [], "code_reviews": [], "summary": {}})
    assert credit["evidence_sufficient"] is False
    result = combine_evidence_and_reviews(credit, human_score=100)
    assert result["status"] == "insufficient_evidence"
    assert result["score"] == 0 and result["components"]["reviewer_points"] is None


def test_some_delivery_evidence_is_scored():
    credit = calculate_contribution_credit({"tasks": [{"status": "done"}], "summary": {}})
    assert combine_evidence_and_reviews(credit, human_score=80)["status"] == "scored"
