"""Pure validation and evidence projection tests; live Ollama is separately required."""
import pytest
from agents.algorithm_agent import validate_advisory, report_evidence, deterministic_complete


def response():
    return {"summary": "Check assumptions before choosing an implementation.", "suggestions": [
        {"type": "TEST_PROPOSAL", "why": "Boundary behavior remains unclear.", "action": "Review empty input behavior.",
         "evidence_refs": ["function-1"]}], "limitations": ["Finite evidence only."]}


def test_valid_advice_and_unknown_reference():
    assert validate_advisory(response(), {"function-1"})["suggestions"]
    with pytest.raises(ValueError):
        validate_advisory(response(), {"foreign"})


@pytest.mark.parametrize("summary", ["O(n) is proven.", "Winner is candidate.", "Latency is 5 ms.", "See https://example.com"])
def test_rejects_new_factual_claims(summary):
    value = response()
    value["summary"] = summary
    with pytest.raises(ValueError):
        validate_advisory(value, {"function-1"})


def test_no_source_or_user_text_in_advisory_context():
    doc = {"functions": [{"current": {"function_id": "id", "source": "SECRET"}, "static": {"patterns": ["recursion"], "test_expectations": ["SECRET"]}, "complexity": {"time_complexity": "O(n)"}}]}
    assert "SECRET" not in str(report_evidence(doc, "pr"))


def test_deterministic_blocker_prevents_complete_status():
    doc = {"status": "completed", "functions": [{"status": "analyzed", "benchmark_status": "blocked"}]}
    assert not deterministic_complete(doc, "pr")


def test_exact_reference_with_false_observation_or_unrelated_action():
    from agents.algorithm_agent import grounded_response
    value = response()
    item = value["suggestions"][0]
    facts = [{"id": "function-1", "benchmark": "blocked"}]
    item.update(field="benchmark", observed="available")
    with pytest.raises(ValueError, match="contradicts"):
        grounded_response(value, facts)
    item.update(observed="blocked")
    with pytest.raises(ValueError, match="address"):
        grounded_response(value, facts)
    item.update(action="Review the benchmark inputs.")
    assert grounded_response(value, facts)["suggestions"][0]["observation"]["value"] == "blocked"


@pytest.mark.parametrize("summary, rejected", [
    ("No complexity bounds were derived for this change.", True),
    ("The change has no derived bounds to compare.", True),
    ("Review the derived bounds before merging.", False)])
def test_rejects_claimed_absence_of_supplied_bounds(summary, rejected):
    from agents.algorithm_agent import grounded_response
    value = response()
    value["summary"] = summary
    value["suggestions"][0].update(field="benchmark", observed="blocked", action="Review the benchmark inputs.")
    facts = [{"id": "function-1", "benchmark": "blocked", "time_bound": "O(1)", "space_bound": "O(1)"}]
    from agents.algorithm_agent import FALLBACK_SUMMARY
    assert grounded_response(value, facts)["summary"] == (FALLBACK_SUMMARY if rejected else summary)
    facts[0].update(time_bound="unknown", space_bound=None)
    assert grounded_response(value, facts)["summary"] == summary


def test_keeps_grounded_suggestions_and_drops_the_rest():
    from agents.algorithm_agent import grounded_response
    facts = [{"id": "function-1", "function_id": "c793484c15797ed7", "time_bound": "O(n log n)", "benchmark": "blocked"},
             {"id": "function-2", "function_id": "51b3ccdc783b53ae", "time_bound": None, "space_bound": "O(n)"}]
    good = {"type": "TEST_PROPOSAL", "evidence_refs": ["function-1"], "field": "time_bound", "observed": "O(n log n)",
            "why": "Function-1 has a time bound of O(n log n) from static analysis.", "action": "Add a large-input time test."}
    invented = {**good, "why": "The time bound O(n^3) is high.", "action": "Rewrite the time loop."}
    wrong_field = {**good, "evidence_refs": ["function-2"], "observed": "O(n log n)"}
    value = {"summary": "Function c793484c15797ed7 is slow.", "suggestions": [invented, good, wrong_field],
             "limitations": ["Static only.", "Seen in 5 runs."]}
    result = grounded_response(value, facts)
    assert [s["why"] for s in result["suggestions"]] == [good["why"]]
    assert result["summary"] != value["summary"] and result["limitations"] == ["Static only."]
    with pytest.raises(ValueError):
        grounded_response({**value, "suggestions": [invented, wrong_field]}, facts)
