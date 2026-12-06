"""Grounded source recommendations from a small local model.

Shapes are taken from live qwen2.5-coder:3b output replayed on RUN-094AA4D42BE4: the
model often writes its explanation in ``analysis`` after the citation and returns bare
citations as recommendations, and it invents fix versions in free text.
"""
import pytest

from domain.services import internal_agent_adapter
from domain.services.quality_advisory import advisory_v1, model_explanations

MYPY = {"id": "FND-6E99F599", "file": "ci/upload_junit_results.py", "line": 24, "rule_id": "MYPY-assignment",
        "severity": "high",
        "message": 'Incompatible types in assignment (expression has type "int", target has type "str | None")'}
B314 = {"id": "FND-4BE228D6", "file": "ci/upload_junit_results.py", "line": 61, "rule_id": "BANDIT-B314",
        "severity": "medium", "message": "Using xml.etree.ElementTree.parse to parse untrusted XML data is known to "
        "be vulnerable to XML attacks. Replace xml.etree.ElementTree.parse with its defusedxml equivalent function "
        "or make sure defusedxml.defuse_stdlib() is called"}  # exact persisted Bandit message
EVIDENCE = {"files_analyzed": 17, "quality_score": 88, "risk_score": 34, "tests": {"coverage": {"line_coverage": None}},
            "static_analysis": {"findings": [MYPY, B314], "total_findings": 14, "actionable_findings": 5,
                                "contextual_diagnostics": 9, "scoring_excluded": 9, "omitted_from_ai": 9}}
C1 = "[ci/upload_junit_results.py:24 MYPY-assignment]"
C2 = "[ci/upload_junit_results.py:61 BANDIT-B314]"


def answer(**fields):
    return {"status": "completed", "analysis": "", "recommendations": [], "critical_issues": [], "errors": [], **fields}


def test_live_shaped_valid_remediations_are_published_as_model_recommendations():
    advisory = advisory_v1(answer(recommendations=[
        f"{C1} Ensure the type of the assigned value matches the target variable's type.",
        f"{C2} Replace xml.etree.ElementTree.parse with defusedxml to prevent XML attacks.",
    ]), EVIDENCE)
    assert [s["finding_id"] for s in advisory["suggestions"]] == [MYPY["id"], B314["id"]]
    first = advisory["suggestions"][0]
    assert (first["source"], first["kind"], first["file"], first["line"], first["rule_id"]) == (
        "model", "source", MYPY["file"], 24, "MYPY-assignment")
    assert advisory["recommendation_source"] == "model" and advisory["model_source_suggestions"] == 2


def test_bare_citations_are_rejected_but_explanations_after_citations_are_kept_when_grounded():
    analysis = (f"{C1} - The assignment of an integer to a string or None variable is not type-safe.\n\n"
                f"{C2} - Using ElementTree.parse on untrusted XML can lead to XML attacks. Use defusedxml.")
    assert model_explanations(analysis, {C1: MYPY, C2: B314})[C1].startswith("The assignment of an integer")
    bare = advisory_v1(answer(analysis=analysis, recommendations=[C1, C2]), EVIDENCE)
    assert bare["suggestions"] == [] and bare["rejected_suggestions"] == 2
    assert bare["recommendation_source"] == "none"
    paired = advisory_v1(answer(analysis=analysis, recommendations=[
        f"{C2} Parse the report with defusedxml.ElementTree instead of xml.etree.ElementTree."]), EVIDENCE)
    assert paired["suggestions"][0]["explanation"].startswith("Using ElementTree.parse on untrusted XML")


@pytest.mark.parametrize("text", [
    f"{C1} Update the type annotation to int and upgrade mypy to 1.11.2.",            # invented version
    f"{C1} Fix the assignment type in backend/app/main.py.",                          # unrelated file path
    f"{C1} The assignment type on line 30 must be int.",                              # wrong line
    f"{C2} This critical XML parse must be replaced with defusedxml.",                # severity inflation
    f"{C2} Add # nosec to the XML parse call.",                                       # suppression
])
def test_ungrounded_model_text_is_withheld(text):
    advisory = advisory_v1(answer(recommendations=[text]), EVIDENCE)
    assert advisory["suggestions"] == [] and advisory["rejected_suggestions"] == 1


def test_grounded_references_to_the_cited_finding_are_allowed():
    advisory = advisory_v1(answer(recommendations=[
        f"{C1} Convert the value on line 24 of upload_junit_results.py to str before the assignment type check."]),
        EVIDENCE)
    assert len(advisory["suggestions"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("outputs, calls, accepted", [
    ([[C1], [f"{C1} Declare the variable with a type that accepts the assigned int value."]], 2, 1),
    ([[f"{C1} Declare the variable with a type that accepts the assigned int value."]], 1, 1),
    ([[C1], [C2]], 2, 0),  # bounded: two attempts, then an honest empty result
])
async def test_one_bounded_corrective_retry_when_no_model_recommendation_survives(monkeypatch, outputs, calls, accepted):
    seen = []

    def node(state):
        seen.append(state.get("format_feedback"))
        return {"analysis": "Findings need review.", "recommendations": outputs[len(seen) - 1],
                "critical_issues": [], "confidence": 0.5, "risk_level": "medium", "errors": []}

    import agents.code_agent as code_agent
    import agents.llm_provider as provider
    monkeypatch.setattr(code_agent, "code_analysis_node", node)
    monkeypatch.setattr(provider, "check_ollama_connection", lambda: True)
    authority = internal_agent_adapter.CodeAuthority({"project_id": "P"}, {"permissions": []}, "TEST")
    result = await internal_agent_adapter.interpret_code(EVIDENCE, {"project_id": "P"}, authority)
    assert len(seen) == calls and seen[0] is None
    assert result["model_attempts"] == calls
    assert result["advisory"]["model_source_suggestions"] == accepted
    if calls == 2:
        assert C1 in seen[1]  # the corrective instruction names real citations only
    if not accepted:  # only vetted (deterministic) advice remains, for B314
        assert result["advisory"]["recommendation_source"] == "deterministic"


CALL = {"id": "FND-E6CE85BA", "file": "ci/upload_junit_results.py", "line": 38, "rule_id": "MYPY-call-overload",
        "severity": "high",
        "message": 'No overload variant of "update" of "MutableMapping" matches argument types "str", "int", "Any | str | None"'}
C3 = "[ci/upload_junit_results.py:38 MYPY-call-overload]"


@pytest.mark.parametrize("text, accepted", [
    # Recorded live qwen2.5-coder:3b output (whole repository and ci/ file runs).
    (f"{C1} <Change the type of 'result' variable to 'str | None'>", False),          # invented identifier
    (f"{C2} tree = defusedxml.ElementTree.parse(xml_file)", False),                     # invented assignment target
    (f"{C2} <Use defusedxml.ElementTree.parse instead of xml.etree.ElementTree.parse>", True),
    (f"{C3} <Replace 'update' with a compatible method that accepts 'str', 'int', and 'Any | str | None'>", True),
])
def test_live_model_identifier_references_must_be_in_the_finding(text, accepted):
    evidence = {**EVIDENCE, "static_analysis": {**EVIDENCE["static_analysis"], "findings": [MYPY, B314, CALL]}}
    advisory = advisory_v1(answer(recommendations=[text]), evidence)
    assert len(advisory["suggestions"]) == int(accepted)
    if accepted:  # placeholder brackets copied from the prompt template are removed
        assert not advisory["suggestions"][0]["action"].startswith("<")


def test_advice_borrowed_from_another_finding_is_withheld():
    """Recorded live output: a defusedxml fix offered for a mypy overload error."""
    evidence = {**EVIDENCE, "static_analysis": {**EVIDENCE["static_analysis"], "findings": [MYPY, B314, CALL]}}
    borrowed = advisory_v1(answer(recommendations=[
        f"{C3} Replace the call to 'update' with its defusedxml equivalent function"]), evidence)
    assert borrowed["suggestions"] == [] and borrowed["rejected_suggestions"] == 1
    own = advisory_v1(answer(analysis=f"{C3}, the call to the update method of a MutableMapping is incorrect.",
                             recommendations=[f"{C3} Use an overload variant of the update method that accepts the correct types"]),
                      evidence)
    assert len(own["suggestions"]) == 1 and own["suggestions"][0]["explanation"].startswith("the call to the update")


B310 = {"id": "FND-2D73E0C0", "file": "ci/upload_junit_results.py", "line": 95, "rule_id": "BANDIT-B310", "severity": "medium",
        "message": "Audit url open for permitted schemes. Allowing use of file:/ or custom schemes is often unexpected."}
B405 = {"id": "FND-2F531D90", "file": "ci/upload_junit_results.py", "line": 8, "rule_id": "BANDIT-B405", "severity": "low",
        "message": "Using xml.etree.ElementTree to parse untrusted XML data is known to be vulnerable to XML attacks. Replace "
                   "xml.etree.ElementTree with the equivalent defusedxml package, or make sure defusedxml.defuse_stdlib() is called."}


def test_recorded_good_live_remediations_survive_the_full_evidence_set():
    evidence = {**EVIDENCE, "static_analysis": {**EVIDENCE["static_analysis"], "findings": [MYPY, CALL, B314, B310, B405]}}
    advisory = advisory_v1(answer(recommendations=[
        f"{C1} Change the type of the assigned variable to match the expected type",
        f"{C3} Use an overload variant of the update method that accepts the correct types",
        f"{C2} Replace xml.etree.ElementTree.parse with its defusedxml equivalent function or call defusedxml.defuse_stdlib()",
    ]), evidence)
    assert [s["rule_id"] for s in advisory["suggestions"]] == ["MYPY-assignment", "MYPY-call-overload", "BANDIT-B314"]
    assert advisory["rejected_suggestions"] == 0


DEPENDENCY = {"ref": "dependency:2", "package": "vitest", "ids": ["GHSA-5gmw-xhrv-c9v3"], "versions": ["3.2.7"],
              "severity": "critical", "direct": True, "components": ["frontend/package-lock.json"],
              "npm_fix": {"package": "vitest", "version": "5.1.2", "major": True}}


def test_three_model_recommendations_never_displace_critical_dependency_guidance():
    """RUN-5F1A45596714: three accepted model suggestions removed the Vitest guidance."""
    evidence = {**EVIDENCE, "dependency_advisories": [DEPENDENCY],
                "static_analysis": {**EVIDENCE["static_analysis"], "findings": [MYPY, CALL, B314]}}
    advisory = advisory_v1(answer(recommendations=[
        f"{C1} Change the type of the assigned variable to match the expected type",
        f"{C3} Use an overload variant of the update method that accepts the correct types",
        f"{C2} Use defusedxml.ElementTree.parse instead of xml.etree.ElementTree"]), evidence)
    assert [s["kind"] for s in advisory["suggestions"]] == ["source", "source", "source", "dependency"]
    assert advisory["recommendation_source"] == "model_and_deterministic"


def test_truncated_analyzer_messages_are_marked():
    advisory = advisory_v1(answer(recommendations=[
        f"{C2} Use defusedxml.ElementTree.parse instead of xml.etree.ElementTree"]), EVIDENCE)
    why = advisory["suggestions"][0]["why"]
    assert len(why) <= 180 and why.endswith("…") and B314["message"].startswith(why[:-1])


def test_cited_source_line_grounds_identifiers_and_never_carries_credentials():
    from domain.services.quality_interpretation import source_line
    source = 'import os\nresult["run_attempt"] = int(attempt)\npassword = "hunter2secret"\n'
    sources = {"ci/upload_junit_results.py": source}
    assert source_line(sources, "ci/upload_junit_results.py", 2) == 'result["run_attempt"] = int(attempt)'
    assert source_line(sources, "ci/upload_junit_results.py", 3) is None          # credential-like content
    assert source_line(sources, "ci/upload_junit_results.py", 1, "BANDIT-B105") is None  # secret rule
    assert source_line(sources, "ci/upload_junit_results.py", 9) is None and source_line({}, "x.py", 1) is None
    grounded = {**MYPY, "code": 'result["run_attempt"] = int(attempt)'}
    evidence = {**EVIDENCE, "static_analysis": {**EVIDENCE["static_analysis"], "findings": [grounded]}}
    text = f"{C1} Annotate 'result' as dict[str, int | str | None] so the int assignment type checks"
    assert len(advisory_v1(answer(recommendations=[text]), evidence)["suggestions"]) == 1
    assert advisory_v1(answer(recommendations=[text]), EVIDENCE)["suggestions"] == []  # ungrounded without the line


def test_build_request_attaches_only_the_cited_line():
    from intelligence.evidence.models import CodeQualityEvidence, Finding, SeverityEnum
    from domain.services.quality_interpretation import build_request
    finding = Finding(id="F", rule_id="MYPY-assignment", source_tool="mypy", severity=SeverityEnum.HIGH,
                      category="type", file_path="a.py", line_number=2, message="Incompatible types")
    evidence = CodeQualityEvidence(repository_id="P", primary_language="python", files_analyzed=1)
    package = build_request("P", "a" * 40, evidence, [finding], {"quality_score": 90},
                            sources={"a.py": "x = 1\ny: str = 2\nz = 3\n"})["package"]
    assert package["static_analysis"]["findings"][0]["code"] == "y: str = 2"


@pytest.mark.parametrize("text, expected", [
    # Recorded live output after the cited line was added to the input.
    (f'{C1} Incompatible types in assignment (expression has type "int", target has type "str | None"). '
     'Remediation: Change the line to result["run_attempt"] = str(attempt) to ensure compatibility',
     'Change the line to result["run_attempt"] = str(attempt) to ensure compatibility'),
    (f'{C1} Incompatible types in assignment (expression has type "int", target has type "str | None")', None),
])
def test_restated_analyzer_messages_are_not_advice(text, expected):
    grounded = {**MYPY, "code": 'result["run_attempt"] = int(attempt)'}
    evidence = {**EVIDENCE, "static_analysis": {**EVIDENCE["static_analysis"], "findings": [grounded]}}
    advisory = advisory_v1(answer(recommendations=[text]), evidence)
    if expected is None:
        assert advisory["suggestions"] == [] and advisory["rejected_suggestions"] == 1
    else:
        assert advisory["suggestions"][0]["action"] == expected


@pytest.mark.parametrize("text, accepted", [
    (f"{C1} Use `int(attempt)` instead of `str(attempt)` to ensure type compatibility", False),  # recorded live, inverted
    (f"{C1} Use `str(attempt)` instead of `int(attempt)` so the stored value matches str | None", True),
    (f"{C1} Replace `int(attempt)` with `str(attempt)` so the value matches the str | None target type", True),
])
def test_advice_that_inverts_the_cited_line_is_withheld(text, accepted):
    grounded = {**MYPY, "code": 'result["run_attempt"] = int(attempt)'}
    evidence = {**EVIDENCE, "static_analysis": {**EVIDENCE["static_analysis"], "findings": [grounded]}}
    assert len(advisory_v1(answer(recommendations=[text]), evidence)["suggestions"]) == int(accepted)


@pytest.mark.parametrize("text, accepted", [
    (f"{C1} result['run_attempt'] = int(attempt)", False),  # RUN-52DE29C4EEA3: the cited line, restated
    (f"{C1} `result[\"run_attempt\"] = int(attempt)`.", False),
    (f"{C1} Store str(attempt) in result['run_attempt'] so the value matches the str | None type", True),
])
def test_restating_the_cited_line_is_not_advice(text, accepted):
    grounded = {**MYPY, "code": 'result["run_attempt"] = int(attempt)'}
    evidence = {**EVIDENCE, "static_analysis": {**EVIDENCE["static_analysis"], "findings": [grounded]}}
    assert len(advisory_v1(answer(recommendations=[text]), evidence)["suggestions"]) == int(accepted)


@pytest.mark.parametrize("text, accepted", [
    (f"{C1} Use `str` instead of `int` for `result[", False),  # RUN-B8AD7C966FB0: cut by malformed model JSON
    (f"{C1} Use `str` instead of `int` for `result[\"run_attempt\"]` to match the str | None target", True),
    (f"{C1} Store str(attempt instead so the value matches the str | None type", False),
])
def test_fragments_of_model_advice_are_withheld(text, accepted):
    grounded = {**MYPY, "code": 'result["run_attempt"] = int(attempt)'}
    evidence = {**EVIDENCE, "static_analysis": {**EVIDENCE["static_analysis"], "findings": [grounded]}}
    advisory = advisory_v1(answer(recommendations=[text]), evidence)
    assert len(advisory["suggestions"]) == int(accepted) and advisory["actionable_findings_given"] == 1


def test_well_known_rules_get_vetted_advice_and_the_model_handles_the_rest():
    from domain.services.quality_advisory import MAX_ACTION
    from domain.services.remediation_catalog import CATALOG
    assert all(len(text) <= MAX_ACTION for text in CATALOG.values())
    evidence = {**EVIDENCE, "dependency_advisories": [DEPENDENCY],
                "static_analysis": {**EVIDENCE["static_analysis"], "findings": [MYPY, CALL, B314, B310, B405]}}
    advisory = advisory_v1(answer(recommendations=[
        f"{C2} Use lxml with resolve_entities=False instead",  # superseded by vetted advice, not counted as rejected
        f"{C1} Change the type of the assigned variable to match the expected type",
    ]), evidence, vetted_remediation=True)
    sources = [(s["rule_id"] if s["kind"] == "source" else s["package"], s["source"]) for s in advisory["suggestions"]]
    # Finding priority order: high mypy findings first, then the medium Bandit finding; then dependency guidance.
    assert sources == [("MYPY-assignment", "model"), ("BANDIT-B314", "vetted"), ("BANDIT-B310", "vetted"),
                       ("vitest", "deterministic")]
    b314 = advisory["suggestions"][1]
    assert b314["action"] == CATALOG["BANDIT-B314"] and "defusedxml" in b314["action"]
    assert advisory["rejected_suggestions"] == 0 and advisory["vetted_suggestions"] == 2
    assert advisory["model_eligible_findings"] == 2 and advisory["recommendation_source"] == "model_and_deterministic"


def test_vetted_findings_alone_do_not_trigger_a_model_retry(monkeypatch):
    import asyncio
    import agents.code_agent as code_agent
    import agents.llm_provider as provider
    calls = []

    def node(state):
        calls.append(1)
        return {"analysis": "x", "recommendations": [], "critical_issues": [], "confidence": 0.5,
                "risk_level": "low", "errors": []}

    monkeypatch.setattr(code_agent, "code_analysis_node", node)
    monkeypatch.setattr(provider, "check_ollama_connection", lambda: True)
    authority = internal_agent_adapter.CodeAuthority({"project_id": "P"}, {"permissions": []}, "TEST")
    evidence = {**EVIDENCE, "static_analysis": {**EVIDENCE["static_analysis"], "findings": [B314, B310]}}
    result = asyncio.run(internal_agent_adapter.interpret_code(evidence, {"project_id": "P"}, authority))
    assert len(calls) == 1 and result["advisory"]["vetted_suggestions"] == 2
    assert result["advisory"]["recommendation_source"] == "deterministic"


def test_the_analyzers_own_fix_wins_over_catalog_and_model():
    ruff = {"id": "FND-RUFF0001", "file": "app/x.py", "line": 1, "rule_id": "RUFF-F401", "severity": "low",
            "message": "`os` imported but unused", "docs_url": "https://docs.astral.sh/ruff/rules/unused-import",
            "tool_fix": "Remove unused import: `os`. Ruff can apply this with `ruff check --fix`."}
    b314 = {**B314, "docs_url": "https://bandit.readthedocs.io/en/1.7.10/blacklists/blacklist_calls.html"}
    evidence = {**EVIDENCE, "static_analysis": {**EVIDENCE["static_analysis"], "findings": [b314, ruff]}}
    advisory = advisory_v1(answer(recommendations=["[app/x.py:1 RUFF-F401] Delete the os import line"]),
                           evidence, vetted_remediation=True)
    by_rule = {s["rule_id"]: s for s in advisory["suggestions"]}
    assert by_rule["RUFF-F401"]["source"] == "tool" and by_rule["RUFF-F401"]["action"] == ruff["tool_fix"]
    assert by_rule["BANDIT-B314"]["source"] == "vetted" and by_rule["BANDIT-B314"]["docs_url"] == b314["docs_url"]
    assert by_rule["RUFF-F401"]["docs_url"] == ruff["docs_url"]
    assert advisory["model_eligible_findings"] == 0
    assert advisory["rejected_suggestions"] == 0
