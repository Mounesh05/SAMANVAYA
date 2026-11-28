"""Closure W1 / I-09: inferred purpose, test evidence and an authoritative contract stay apart.

A function whose structure suggests a purpose, with a test that exercises it, still
has: an INFERRED purpose (never verified), OBSERVED test expectations (never
executed or treated as authority) and no verified contract. Only an approved
contract (algorithm contract service) can make a function executable; that gate is
covered by tests/test_pr_algorithm_intelligence.py.
"""

import asyncio

from intelligence.algorithms.compatibility import provisional_relationships
from intelligence.algorithms.discovery.service import discover_sources

SOURCES = {
    "lib/order.py": "def arrange(values):\n    return sorted(values)\n",
    "tests/test_order.py": "from lib.order import arrange\n\ndef test_arrange():\n    assert arrange([3, 1, 2]) == [1, 2, 3]\n",
}


def discovered():
    report = asyncio.run(discover_sources(SOURCES, "repo", "rev"))
    return report, next(f for f in report.functions if f.name == "arrange")


def test_purpose_is_inferred_tests_are_observed_and_no_contract_is_claimed():
    report, function = discovered()
    assert function.task_hypotheses and all(h.status == "INFERRED" for h in function.task_hypotheses)
    assert all("No authoritative function contract has been verified." in h.missing_information
               for h in function.task_hypotheses)
    expectations = [e for e in function.evidence if e.kind == "test_expectation"]
    assert expectations and all(e.status == "OBSERVED" for e in expectations)
    assert all("not executed" in e.detail for e in expectations)
    assert set(function.requirement_evidence_refs) <= {e.id for e in function.evidence}
    assert function.verified_contract is None
    assert any("inferred purpose is not a functional requirement" in u for u in function.uncertainty)
    assert any("do not establish correctness" in line for line in report.limitations)


def test_a_shared_inferred_purpose_alone_never_relates_two_functions():
    _, function = discovered()
    other = function.model_copy(update={"function_id": "other", "path": "lib/other.py", "qualified_name": "other",
                                        "callers": [], "evidence": []}).model_dump(mode="json")
    before = {"functions": [function.model_copy(update={"callers": [], "evidence": []}).model_dump(mode="json")]}
    assert provisional_relationships(before, {"functions": [other]}, "base", "head") == []
