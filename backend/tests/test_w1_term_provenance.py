"""Closure W1 / SEM-05, I-07: every term of a bound has a source; no n is invented or dropped.

The ten required cases of the closure semantic architecture ("Required tests"),
using heap-scheduling and repeated-sort shapes. Every expected bound is derived by
hand. A bound is compared as the engine's normalized expression, and each
non-constant top-level statement must be named as the provenance of its term.
"""

import ast
import textwrap

import pytest

from intelligence.algorithms.discovery import complexity


def estimate(source):
    module = ast.parse("import heapq\n" + textwrap.dedent(source))
    node = module.body[1]
    node._analysis_module = module
    return complexity.estimate(node, node.name, facts=(), parameter_annotations={})


def provenance(record):
    return [line for line in record["derivation"] if line.startswith("Term provenance:")]


def excluded(record):
    return [line for line in record["derivation"] if line.startswith("Excluded dimension:")]


HEAP_ONLY = """
def schedule(n, tasks):
    heap = []
    for t in tasks:
        heapq.heappush(heap, t)
    out = []
    while heap:
        out.append(heapq.heappop(heap))
    return out
"""

SCAN_THEN_HEAP = """
def schedule(jobs, tasks):
    total = 0
    for j in jobs:
        total += j
    heap = []
    for t in tasks:
        heapq.heappush(heap, t)
    while heap:
        heapq.heappop(heap)
    return total
"""


def test_1_only_the_heap_size_controls_work_and_n_is_not_invented():
    record = estimate(HEAP_ONLY)
    # m pushes and m pops of O(log m) each; the parameter 'n' is never used.
    assert (record["time_complexity"], record["dimension_bindings"]) == ("O(n log n)", {"n": "tasks"})
    assert excluded(record) == ["Excluded dimension: parameter 'n' controls no analysed operation, "
                                "so it introduces no term."]
    assert provenance(record) == ["Term provenance: Lines 5-6 contribute O(n log n).",
                                  "Term provenance: Lines 8-9 contribute O(n log n)."]


def test_2_independent_work_keeps_both_dimensions():
    record = estimate("def f(xs, ys):\n    a = sorted(xs)\n    b = sorted(ys)\n    return a, b\n")
    assert record["time_complexity"] == "O(n log n + m log m)"
    assert record["dimension_bindings"] == {"n": "xs", "m": "ys"}
    assert provenance(record) == ["Term provenance: Line 3 contributes O(n log n).",
                                  "Term provenance: Line 4 contributes O(m log m)."]


def test_3_a_genuine_preprocessing_scan_is_retained():
    record = estimate(SCAN_THEN_HEAP)
    assert record["time_complexity"] == "O(n + m log m)"
    assert record["dimension_bindings"] == {"n": "jobs", "m": "tasks"}
    assert "Term provenance: Lines 5-6 contribute O(n)." in provenance(record)


def test_heap_growth_through_heappush_is_auxiliary_space():
    # Before: heappush was not a growth site, so the heap of m entries was O(1) space.
    assert estimate(SCAN_THEN_HEAP)["space_complexity"] == "O(m)"


def test_4_an_unused_parameter_introduces_no_dimension():
    record = estimate("def f(n, tasks):\n    return sorted(tasks)\n")
    assert (record["time_complexity"], record["dimension_bindings"]) == ("O(n log n)", {"n": "tasks"})
    assert len(excluded(record)) == 1 and "'n'" in excluded(record)[0]


@pytest.mark.parametrize("source", [
    # A copy has exactly the size of its source: one dimension, proven by the copy.
    "def f(xs):\n    ys = list(xs)\n    ys.sort()\n    t = 0\n    for x in xs:\n        t += x\n    return ys, t\n",
    # A slice is at most its source: it shares the source's dimension.
    "def f(xs):\n    half = xs[: len(xs) // 2]\n    return sorted(half)\n",
])
def test_5_a_proven_derived_size_shares_the_dimension(source):
    record = estimate(source)
    assert (record["time_complexity"], record["dimension_bindings"]) == ("O(n log n)", {"n": "xs"})


def test_6_an_unknown_relation_is_not_assumed():
    record = estimate("def f(xs, k):\n    out = []\n    for i in range(k):\n        out.append(sorted(xs))\n    return out\n")
    assert record["time_complexity"] == "O(n·m log m)"
    assert record["dimension_bindings"] == {"n": "k", "m": "xs"}


def test_7_repeated_sorting_keeps_the_repeated_factor():
    record = estimate("def f(tasks):\n    order = []\n    for t in tasks:\n        order.append(t)\n"
                      "        order.sort()\n    return order\n")
    # n sorts of up to n entries: sum of i log i is Theta(n^2 log n).
    assert record["time_complexity"] == "O(n² log n)"


def test_8_a_custom_method_of_unknown_cost_is_not_constant():
    record = estimate("def f(xs, store):\n    for x in xs:\n        store.put(x)\n    return store\n")
    assert record["time_complexity"] is None and record["status"] == "unknown"
    assert provenance(record) == []


def test_9_recursion_with_an_uncertain_decrease_has_no_recurrence():
    record = estimate("def f(xs):\n    if not xs:\n        return 0\n    return f(g(xs)) + 1\n")
    assert record["time_complexity"] is None and record["confidence"] == "none"


def test_10_bounds_are_compared_as_expressions_not_strings():
    # Equivalent sums written in a different order normalize to one expression.
    a = estimate("def f(xs, ys):\n    p = sorted(xs)\n    q = sorted(ys)\n    return p, q\n")
    b = estimate("def f(xs, ys):\n    q = sorted(ys)\n    p = sorted(xs)\n    return p, q\n")
    dims_a = {v: k for k, v in a["dimension_bindings"].items()}
    dims_b = {v: k for k, v in b["dimension_bindings"].items()}
    rename = {dims_b[name]: dims_a[name] for name in dims_a}
    restated = "".join(rename.get(c, c) for c in b["time_complexity"])
    terms = lambda text: sorted(t.strip() for t in text[2:-1].split("+"))  # noqa: E731
    assert terms(restated) == terms(a["time_complexity"])


def test_unknown_extend_growth_is_unknown_space_not_constant():
    record = estimate("def f(xs):\n    out = []\n    for x in xs:\n        out.extend(g(x))\n    return out\n")
    assert record["space_complexity"] is None
