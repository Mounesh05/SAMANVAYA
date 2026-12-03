"""Soundness and coverage regressions from the Phase 2 independent starter fixtures.

Expectations are derived by hand from the programs (operation counts, retained elements),
never by running a candidate. Each case reproduced a defect in the semantic cost engine.
"""
import shutil

import pytest

from intelligence.algorithms.semantic import analyze, lower

PYTHON = '''
def predicate(xs):
    return any(x == y for x in xs for y in xs if x != y)

def shadowed(xs):
    def len(values):
        return sum(1 for _ in values)
    total = 0
    for _ in xs:
        total += len(xs)
    return total

class Vessel:
    def __init__(self):
        self.items = []
    def put(self, item):
        self.items.append(item)
    def tally(self):
        out = 0
        for item in self.items:
            out += item
        return out

def custom_container(xs):
    v = Vessel()
    for x in xs:
        v.put(x)
    return v.tally()

class Base:
    def __init__(self):
        self.items = []

class Derived(Base):
    def put(self, item):
        self.items.append(item)

def inherited_ctor(xs):
    d = Derived()
    for x in xs:
        d.put(x)
    return 0

def add(lst, x):
    lst.append(x)

def fill(xs):
    out = []
    for x in xs:
        add(out, x)
    return 0

def fill_twice(xs):
    out = []
    for x in xs:
        for y in xs:
            add(out, y)
    return 0

def bounded(xs):
    i = 0
    while i < len(xs):
        i += 1
    return i
'''

JAVASCRIPT = '''
function dynamicBound(xs) {
  const alias = xs;
  let i = 0;
  while (i < xs.length) {
    alias.push(0);
    i += 1;
  }
  return i;
}
function bounded(xs) {
  let i = 0;
  while (i < xs.length) { i += 1; }
  return i;
}
class Vessel {
  constructor() { this.items = []; }
  put(item) { this.items.push(item); }
  tally() { let out = 0; for (const item of this.items) { out += item; } return out; }
}
function container(xs) {
  const v = new Vessel();
  for (const x of xs) { v.put(x); }
  return v.tally();
}
'''


def result(source, language, name):
    return analyze(lower(source, "fixture", language), name)


@pytest.mark.parametrize("name, time", [("predicate", "O(n²)"), ("shadowed", "O(n²)")])
def test_generator_expressions_consumed_by_builtins_are_sized(name, time):
    record = result(PYTHON, "python", name)
    assert record["status"] == "estimated" and record["time_complexity"] == time


def test_shadowed_builtin_uses_the_local_definition():
    # The local len is linear; applying builtin len (O(1)) would understate the total as O(n).
    assert result(PYTHON, "python", "shadowed.len")["time_complexity"] == "O(n)"


@pytest.mark.parametrize("name", ["custom_container", "inherited_ctor"])
def test_python_classes_resolve_and_retain_their_elements(name):
    record = result(PYTHON, "python", name)
    assert record["status"] == "estimated"
    assert record["time_complexity"] == "O(n)" and record["space_complexity"] == "O(n)"
    if name == "custom_container":
        assert "amortized" in record["cases"]


@pytest.mark.parametrize("name, time, space", [("fill", "O(n)", "O(n)"), ("fill_twice", "O(n²)", "O(n²)")])
def test_growth_inside_a_called_helper_is_multiplied_by_the_callers_loop(name, time, space):
    record = result(PYTHON, "python", name)
    assert (record["time_complexity"], record["space_complexity"]) == (time, space)


def test_external_base_constructor_is_not_assumed_free():
    source = "import collections\nclass Q(collections.UserList):\n    pass\n\ndef make(xs):\n    q = Q()\n    return 0\n"
    record = result(source, "python", "make")
    assert record["status"] != "estimated"
    assert any("external base" in reason for reason in record["unknown_reasons"])


node = pytest.mark.skipif(not shutil.which("node"), reason="Node parser runtime unavailable")


@node
def test_a_loop_bound_that_grows_through_an_alias_is_not_given_a_finite_bound():
    """The engine previously reported O(n) tight for a loop that may never terminate."""
    record = result(JAVASCRIPT, "javascript", "dynamicBound")
    assert record["status"] != "estimated" and record["time_complexity"] in (None, "unknown")
    assert any("changes size inside the loop" in reason for reason in record["unknown_reasons"])


@node
def test_an_unmodified_collection_bound_is_still_linear():
    record = result(JAVASCRIPT, "javascript", "bounded")
    assert record["status"] == "estimated" and record["time_complexity"] == "O(n)"


def test_python_unmodified_collection_bound_is_still_linear():
    record = result(PYTHON, "python", "bounded")
    assert record["status"] == "estimated" and record["time_complexity"] == "O(n)"


@node
def test_javascript_instance_state_counts_toward_auxiliary_space():
    record = result(JAVASCRIPT, "javascript", "container")
    assert (record["time_complexity"], record["space_complexity"]) == ("O(n)", "O(n)")


SECOND = '''
import heapq
from heapq import heappush, heappop

def top_k(xs, k):
    heap = []
    for x in xs:
        heapq.heappush(heap, x)
        if len(heap) > k:
            heapq.heappop(heap)
    return heap

def top_k_imported(xs, k):
    heap = []
    for x in xs:
        heappush(heap, x)
        if len(heap) > k:
            heappop(heap)
    return heap

def lcs(a, b):
    table = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                table[i][j] = table[i - 1][j - 1] + 1
            else:
                table[i][j] = max(table[i - 1][j], table[i][j - 1])
    return table[len(a)][len(b)]

def pair(a, b):
    return max(a, b)

def merge_sort(xs):
    if len(xs) <= 1:
        return xs
    mid = len(xs) // 2
    left = merge_sort(xs[:mid])
    right = merge_sort(xs[mid:])
    out = []
    i = j = 0
    while i < len(left) and j < len(right):
        if left[i] <= right[j]:
            out.append(left[i]); i += 1
        else:
            out.append(right[j]); j += 1
    out.extend(left[i:])
    out.extend(right[j:])
    return out

def halves(xs):
    if len(xs) <= 1:
        return 0
    mid = len(xs) // 2
    return halves(xs[:mid]) + halves(xs[mid:])

def fib_memo(n, memo=None):
    if memo is None:
        memo = {}
    if n <= 1:
        return n
    if n in memo:
        return memo[n]
    memo[n] = fib_memo(n - 1, memo) + fib_memo(n - 2, memo)
    return memo[n]
'''


@pytest.mark.parametrize("name", ["top_k", "top_k_imported"])
def test_a_heap_growing_inside_its_loop_is_not_costed_at_its_initial_size(name):
    """heappush/heappop cost O(log k); costing them at the initial size 1 reported O(n) tight.

    The heap holds at most its initial size plus one element per iteration, so O(n log n) is a sound upper bound.
    """
    record = result(SECOND, "python", name)
    assert (record["status"], record["time_complexity"], record["time_bound"]) == ("estimated", "O(n log n)", "upper")


GROWTH = '''
import heapq
def nested_push(xs):
    heap = []
    for x in xs:
        for y in xs:
            heapq.heappush(heap, y)
    return 0

def extend_scan(xs):
    out = []
    for x in xs:
        out.extend(xs)
        len(out)
    return 0

def growing_search(xs):
    seen = []
    for x in xs:
        if x not in seen:
            seen.append(x)
    return seen
'''


def test_growth_inside_an_inner_loop_keeps_the_size_unbounded():
    record = result(GROWTH, "python", "nested_push")
    assert record["time_complexity"] is None
    assert any("loop-carried collection size" in reason for reason in record["unknown_reasons"])


@pytest.mark.parametrize("name, time, bound", [("extend_scan", "O(n²)", "tight"), ("growing_search", "O(n²)", "upper")])
def test_growing_collections_are_bounded_by_the_loop(name, time, bound):
    record = result(GROWTH, "python", name)
    assert (record["status"], record["time_complexity"], record["time_bound"]) == ("estimated", time, bound)


def test_dynamic_programming_table_is_sized_in_time_and_space():
    record = result(SECOND, "python", "lcs")
    assert (record["status"], record["time_complexity"], record["space_complexity"]) == ("estimated", "O(n·m)", "O(n·m)")


def test_min_and_max_of_several_values_compare_their_arguments():
    assert result(SECOND, "python", "pair")["time_complexity"] == "O(1)"


def test_unbounded_work_per_call_never_solves_a_recurrence_as_constant():
    """merge_sort's merge step reads unsized recursive results; it must not become T(n)=2T(n/2)+O(1)."""
    record = result(SECOND, "python", "merge_sort")
    assert record["time_complexity"] is None and record["status"] == "unknown"


def test_recursion_on_slices_is_measured_by_size_and_charges_the_copies():
    record = result(SECOND, "python", "halves")
    assert record["status"] == "estimated"
    assert (record["time_complexity"], record["space_complexity"]) == ("O(n log n)", "O(n)")
    assert record["dimension_bindings"] == {"n": "number of elements in parameter 'xs'"}


def test_a_leading_statement_that_does_not_recurse_does_not_hide_the_base_case():
    record = result(SECOND, "python", "fib_memo")
    assert record["status"] == "estimated" and not record["unknown_reasons"]
