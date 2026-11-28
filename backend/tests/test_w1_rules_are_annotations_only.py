"""Closure I-01/I-02: structural rules are legacy annotations, never gates.

Generic analysis (complexity, control flow) must not depend on whether a named
pattern matched, a novel algorithm with no matching pattern still gets a useful
report, the rule registry cannot grow, and an inferred purpose alone never pairs
two functions for comparison. No source is executed.
"""

import asyncio
import ast

import pytest

from domain.services.pr_algorithm_intelligence_service import static_findings
from intelligence.algorithms.compatibility import provisional_relationships
from intelligence.algorithms.discovery import complexity
from intelligence.algorithms.discovery.rules import PATTERN_RULES, PatternRule, register_rule
from intelligence.algorithms.discovery.service import discover_sources

NOVEL = """
def braid(left, right):
    woven = []
    for a in left:
        for b in right:
            if (a ^ b) & 1:
                woven.append(a * b)
    return woven
"""


def test_the_rule_registry_is_frozen():
    before = dict(PATTERN_RULES)
    with pytest.raises(RuntimeError):
        register_rule(PatternRule("new_named_algorithm", lambda f: [], "never"))
    assert PATTERN_RULES == before


def test_a_novel_algorithm_without_a_named_pattern_still_gets_structure_and_bounds():
    report = asyncio.run(discover_sources({"m.py": NOVEL}, "fixture", "revision"))
    function, = report.functions
    record = static_findings(function.model_dump(), NOVEL)
    assert record["complexity"]["time_complexity"] == "O(n·m)"
    assert record["complexity"]["space_complexity"] == "O(n·m)"
    assert function.structure.get("control_flow", {}).get("status") == "available"


def test_bounds_do_not_change_when_pattern_results_are_removed():
    source = "import heapq\ndef f(tasks):\n    heap = list(tasks)\n    heapq.heapify(heap)\n    out = []\n" \
             "    while heap:\n        out.append(heapq.heappop(heap))\n    return out\n"
    report = asyncio.run(discover_sources({"m.py": source}, "fixture", "revision"))
    function = report.functions[0].model_dump()
    assert function["detected_patterns"], "fixture must match a legacy pattern"
    with_patterns = static_findings(function, source)["complexity"]
    without = static_findings({**function, "detected_patterns": [], "task_hypotheses": []}, source)["complexity"]
    keys = ("time_complexity", "space_complexity", "dimension_bindings", "status")
    assert {k: with_patterns[k] for k in keys} == {k: without[k] for k in keys}


def test_renaming_does_not_change_the_derived_bound():
    named = "def heap_sort_items(items):\n    return sorted(items)\n"
    renamed = "def zq(v):\n    return sorted(v)\n"
    a = complexity.estimate(ast.parse(named).body[0], "heap_sort_items")
    b = complexity.estimate(ast.parse(renamed).body[0], "zq")
    assert (a["time_complexity"], a["space_complexity"]) == (b["time_complexity"], b["space_complexity"])


def test_an_inferred_purpose_alone_never_pairs_unrelated_functions():
    before = {"function_id": "a", "path": "one.py", "qualified_name": "total", "source_hash": "h1",
              "task_hypotheses": [{"kind": "collection_aggregation"}], "callers": [], "evidence": []}
    after = {"function_id": "b", "path": "two.py", "qualified_name": "score", "source_hash": "h2",
             "task_hypotheses": [{"kind": "collection_aggregation"}], "callers": [], "evidence": []}
    assert provisional_relationships({"functions": [before]}, {"functions": [after]}, "r1", "r2") == []


def test_inferred_purpose_still_annotates_a_structurally_related_pair():
    before = {"function_id": "a", "path": "m.py", "qualified_name": "solve", "source_hash": "h1",
              "task_hypotheses": [{"kind": "collection_ordering"}], "callers": [], "evidence": []}
    after = {**before, "function_id": "b", "source_hash": "h2"}
    relationship, = provisional_relationships({"functions": [before]}, {"functions": [after]}, "r1", "r2")
    assert relationship["reasons"] == ["same_lexical_function_identity", "related_inferred_task_context"]
    assert relationship["status"] == "PROVISIONAL"
