"""Function classification and discovery.

Syntax only: no source is executed. Fixtures are trusted local strings.
"""

import asyncio

import pytest

from intelligence.algorithms.discovery.classification import (
    APPLICATION, HELPER, NESTED, TEST, TEST_HELPER, classify,
)
from intelligence.algorithms.discovery.service import discover_sources


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("path,qualified,name,expected", [
    ("backend/app/advanced_algorithms.py", "schedule", "schedule", APPLICATION),
    ("backend/tests/test_advanced_algorithms.py", "test_schedule", "test_schedule", TEST),
    ("backend/tests/test_advanced_algorithms.py", "sample_tasks", "sample_tasks", TEST_HELPER),
    ("backend/app/advanced_algorithms.py", "test_coverage", "test_coverage", TEST),
    ("src/lib/parser.ts", "parse", "parse", APPLICATION),
    ("src/lib/parser.test.ts", "parses input", "parses input", TEST_HELPER),
    ("src/lib/parser.test.ts", "it_parses_input", "it_parses_input", TEST),
    ("app/advanced_algorithms.py", "schedule.<lambda>@12:9", "<lambda>", NESTED),
    ("app/models.py", "Container.render", "render", NESTED),
])
def test_classification_follows_path_and_identifier_shape_only(path, qualified, name, expected):
    assert classify(path, qualified, name)["category"] == expected


def test_lambda_classification_attributes_the_enclosing_definition():
    record = classify("app/algorithms.py", "schedule_with_heap.<lambda>@40:16", "<lambda>")
    assert record["category"] == NESTED
    assert record["attribution"] == "schedule_with_heap"


def test_a_constant_plain_function_is_a_helper_rather_than_an_algorithm():
    record = classify("app/algorithms.py", "sample", "sample",
                      patterns=[], complexity={"status": "estimated", "time_complexity": "O(1)"})
    assert record["category"] == HELPER
    assert any("constant" in reason for reason in record["reasons"])


def test_observed_structure_is_never_called_a_helper():
    record = classify("app/algorithms.py", "explore", "explore",
                      patterns=["fifo_graph_traversal"],
                      complexity={"status": "estimated", "time_complexity": "O(V + E)"})
    assert record["category"] == APPLICATION


def test_classification_always_declares_its_limitations():
    record = classify("app/algorithms.py", "solve", "solve")
    assert record["limitations"] and record["method"] == "static-function-classification-v1"
    assert record["attribution"] is None and record["is_test"] is False


def test_no_repository_function_or_framework_name_is_matched():
    # Only structure may drive the decision: a plausible application function in a
    # non-test path with a non-test name must never be labelled a test.
    for name in ("latest_report", "contest_entry", "attestation", "special_case"):
        assert classify("app/reporting.py", name, name)["category"] == APPLICATION


@pytest.mark.parametrize("path,source,expected", [
    ("x.js", "function f(x){return x+1}", "O(1)"),
    ("x.js", "function f(xs,ys){let s=0;for(const x of xs){s+=x;}for(const y of ys){s+=y;}return s;}", "O(n + m)"),
    ("x.js", "function f(xs,ys){let s=0;for(const x of xs){for(const y of ys){s+=x*y;}}return s;}", "O(n·m)"),
    ("x.ts", "function f(n:number){let s=0;for(let i=0;i<n;i++){for(let j=0;j<i;j++){s+=j;}}return s;}", "O(n²)"),
    ("x.ts", "function f(xs:number[]){return xs.sort()}", "O(n log n)"),
])
def test_js_ts_cost_discovery_supported_subset(path, source, expected):
    from domain.services.pr_algorithm_intelligence_service import static_findings
    report = asyncio.run(discover_sources({path: source}, "fixture-repository", "fixture-revision"))
    assert report.functions, report.diagnostics
    record = static_findings(report.functions[0].model_dump(), source)["complexity"]
    assert record["method"] == "samanvaya-semantic-cost/1"
    if ".sort()" in source:
        assert record["space_status"] == "conditional"
        assert any("V8" in assumption for assumption in record["assumptions"])
    assert record["time_complexity"] == expected


@pytest.mark.parametrize("path", ["input.ts", "input.js"])
def test_element_magnitude_is_independent_of_collection_length(path):
    from domain.services.pr_algorithm_intelligence_service import static_findings

    source = "function f(xs){let s=0;for(const x of xs){for(let j=0;j<x;j++){s+=j;}}return s;}"
    report = asyncio.run(discover_sources({path: source}, "fixture", "revision"))
    function, = report.functions
    record = static_findings(function.model_dump(), source)["complexity"]
    # Each outer pass costs one plus the element value in the scalar model.
    assert record["time_complexity"] == "O(n·m)"
    assert record["dimension_bindings"] == {"n": "number of elements in parameter 'xs'",
                                             "m": "largest non-negative element value in 'xs'"}


def test_growing_string_requires_an_allocation_model():
    from domain.services.pr_algorithm_intelligence_service import static_findings

    source = 'function join(xs){let s="";for(const x of xs){s+=x;}return s;}'
    report = asyncio.run(discover_sources({"input.js": source}, "fixture", "revision"))
    function, = report.functions
    record = static_findings(function.model_dump(), source)["complexity"]
    assert record["space_complexity"] is None
    assert any("String" in reason for reason in record["unknown_reasons"])


@pytest.mark.parametrize("path,source", [
    ("a.py", "def f(x, y):\n v = x\n if x:\n  v = y\n return v"),
    ("a.js", "function f(x,y){let v=x;if(x){v=y;}return v;}"),
    ("a.ts", "function f(x:number,y:number){let v=x;if(x){v=y;}return v;}"),
])
def test_branch_join_preserves_both_possible_definitions(path, source):
    report = asyncio.run(discover_sources({path: source}, "fixture", "revision"))
    function, = report.functions
    flow = function.structure["control_flow"]
    assert flow["status"] == "available"
    returned, = [block for block in flow["blocks"] if block["op"] == "return"]
    sites = [flow["blocks"][i] for i in returned["reaching"]["v"]]
    assert {s["aliases"]["v"] for s in sites} == {"x", "y"}


RECURSIVE_BINARY_SEARCH = """
def search(xs, target, lo, hi):
    if lo > hi:
        return -1
    mid = (lo + hi) // 2
    if xs[mid] == target:
        return mid
    elif xs[mid] < target:
        return search(xs, target, mid + 1, hi)
    else:
        return search(xs, target, lo, mid - 1)
"""


