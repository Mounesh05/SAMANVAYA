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
    assert grounded_response(value, facts)["summary"] == FALLBACK_SUMMARY
    facts[0].update(time_bound="unknown", space_bound=None)
    assert grounded_response(value, facts)["summary"] == FALLBACK_SUMMARY


def test_keeps_grounded_suggestions_and_drops_the_rest():
    from agents.algorithm_agent import grounded_response
    facts = [{"id": "function-1", "function_id": "c793484c15797ed7", "time_bound": "O(n log n)", "benchmark": "blocked"},
             {"id": "function-2", "function_id": "51b3ccdc783b53ae", "time_bound": None, "space_bound": "O(n)"}]
    good = {"type": "TEST_PROPOSAL", "evidence_refs": ["function-1"], "field": "time_bound", "observed": "O(n log n)",
            "why": "Function-1 has a time bound of O(n log n) from static analysis.", "action": "Add a large-input time test."}
    invented = {**good, "why": "The time bound O(n^3) is high.", "action": "Rewrite the time loop."}
    wrong_field = {**good, "evidence_refs": ["function-2"], "observed": "O(n^2)"}
    value = {"summary": "Function c793484c15797ed7 is slow.", "suggestions": [invented, good, wrong_field],
             "limitations": ["Static only.", "Seen in 5 runs."]}
    result = grounded_response(value, facts)
    assert [s["why"] for s in result["suggestions"]] == ["Time bound = O(n log n)"]
    assert result["summary"] != value["summary"] and result["limitations"] == []
    with pytest.raises(ValueError):
        grounded_response({**value, "suggestions": [invented, wrong_field]}, facts)


def test_true_observation_cited_against_the_wrong_fact_is_rejected():
    from agents.algorithm_agent import grounded_response
    facts = [{"id": "candidate-1", "correctness": "FAIL", "eligibility": "INELIGIBLE"},
             {"id": "decision", "suitability": "NO_ELIGIBLE_IMPLEMENTATION", "unknown_requirements": 3}]
    item = {"type": "REQUIREMENT_PROPOSAL", "evidence_refs": ["candidate-1"], "field": "unknown_requirements", "observed": "3",
            "why": "There are 3 unknown requirements for this task.", "action": "Ask the author to state the unknown requirements."}
    with pytest.raises(ValueError):
        grounded_response({"summary": "x", "suggestions": [item], "limitations": []}, facts)
    item["evidence_refs"] = ["decision"]
    result = grounded_response({"summary": "Review the requirements.", "suggestions": [item], "limitations": []}, facts)
    assert result["suggestions"][0]["evidence_refs"] == ["decision"]
    assert result["suggestions"][0]["observation"] == {"ref": "decision", "field": "unknown_requirements", "value": 3}
    contradiction = {**item, "evidence_refs": ["candidate-1"], "field": "eligibility", "observed": "NO_ELIGIBLE_IMPLEMENTATION",
                     "why": "Eligibility is low.", "action": "Review eligibility."}
    with pytest.raises(ValueError, match="contradicts"):
        grounded_response({"summary": "x", "suggestions": [contradiction], "limitations": []}, facts)


@pytest.mark.parametrize("why", ["There are 30 unknown requirements.", "It takes 3.5 seconds per requirement."])
def test_quoted_counts_do_not_excuse_other_numbers(why):
    from agents.algorithm_agent import grounded_response
    facts = [{"id": "decision", "unknown_requirements": 3}]
    item = {"type": "REQUIREMENT_PROPOSAL", "evidence_refs": ["decision"], "field": "unknown_requirements", "observed": "3",
            "why": why, "action": "Ask the author to state the unknown requirements."}
    with pytest.raises(ValueError):
        grounded_response({"summary": "x", "suggestions": [item], "limitations": []}, facts)


def test_overlong_prose_is_cut_back_to_whole_sentences_and_foreign_script_is_rejected():
    from agents.algorithm_agent import grounded_response
    facts = [{"id": "function-1", "time_bound": "O(1)"}]
    item = {"type": "EXPLANATION", "evidence_refs": ["function-1"], "field": "time_bound", "observed": "O(1)",
            "why": "The time bound of function-1 is constant. " + "It stays cheap for large inputs too " * 8,
            "action": "Add a time test for function-1."}
    why = grounded_response({"summary": "x", "suggestions": [item], "limitations": []}, facts)["suggestions"][0]["why"]
    assert why == "Time bound = O(1)"
    for bad in ({**item, "why": "No full sentence " * 20}, {**item, "action": "Add a time test for lookup速度."}):
        with pytest.raises(ValueError):
            grounded_response({"summary": "x", "suggestions": [bad], "limitations": []}, facts)


@pytest.mark.asyncio
async def test_model_schema_has_no_length_cap_that_would_cut_prose_mid_word(monkeypatch):
    import json
    from agents import algorithm_agent
    sent = {}

    class Reply:
        content = b"{}"
        def raise_for_status(self): pass
        def json(self):
            return {"done": True, "model": "m", "response": json.dumps({"summary": "Bounds recorded.", "limitations": [],
                    "suggestions": [{"type": "EXPLANATION", "evidence_refs": ["function-1"], "field": "time_bound",
                                     "observed": "O(1)", "why": "The time bound is constant.", "action": "Add a time test."}]})}

    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, json): sent.update(json); return Reply()

    monkeypatch.setattr(algorithm_agent.httpx, "AsyncClient", Client)
    monkeypatch.setattr(algorithm_agent.settings, "OLLAMA_BASE_URL", "http://localhost:11434")
    await algorithm_agent.infer([{"id": "function-1", "time_bound": "O(1)"}])
    schema = sent["format"]
    assert "maxLength" not in schema["properties"]["summary"]
    assert not {"maxLength"} & set(schema["$defs"]["GroundedSuggestion"]["properties"]["why"])
    assert not {"maxLength"} & set(schema["$defs"]["GroundedSuggestion"]["properties"]["action"])


def test_missing_field_value_is_reported_for_its_own_function():
    from agents.algorithm_agent import grounded_response
    facts = [{"id": "function-1", "benchmark": "blocked"}, {"id": "function-2", "benchmark": None}]
    value = response()
    item = value["suggestions"][0]
    item.update(evidence_refs=["function-2"], field="benchmark", observed="null",
                why="Benchmark testing is impossible.", action="Run a benchmark with varied inputs.")
    assert grounded_response(value, facts)["suggestions"][0]["why"] == "Benchmark was not recorded."
    item.update(evidence_refs=["function-1", "function-2"], observed="blocked")
    with pytest.raises(ValueError):
        grounded_response(value, facts)
