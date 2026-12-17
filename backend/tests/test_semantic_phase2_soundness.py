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


def test_merge_sort_sizes_its_recursive_results_by_exact_element_count():
    """Every return holds at most |xs| elements (counted exactly), so T(n) = 2T(n/2) + O(n)."""
    record = result(SECOND, "python", "merge_sort")
    assert (record["status"], record["time_complexity"], record["space_complexity"]) == ("estimated", "O(n log n)", "O(n)")


def test_recursion_on_slices_is_measured_by_size_and_charges_the_copies():
    record = result(SECOND, "python", "halves")
    assert record["status"] == "estimated"
    assert (record["time_complexity"], record["space_complexity"]) == ("O(n log n)", "O(n)")
    assert record["dimension_bindings"] == {"n": "number of elements in parameter 'xs'"}


def test_a_leading_statement_that_does_not_recurse_does_not_hide_the_base_case():
    record = result(SECOND, "python", "fib_memo")
    assert record["status"] == "estimated" and not record["unknown_reasons"]


UNTYPED = {
    "python": '''
def alias_growth(xs, ys):
    alias = xs
    for y in ys:
        alias.append(y)
    total = 0
    for x in xs:
        total += x
    return total

def dynamic_bound(xs):
    alias = xs
    i = 0
    while i < len(xs):
        alias.append(0)
        i += 1
    return i

def grows_while_iterating(xs):
    for x in xs:
        xs.append(x)

def dict_like(xs):
    xs.append(1)
    return xs.get(0)
''',
    "javascript": '''
function grow(xs, ys) { const a = xs; for (const y of ys) a.push(y); let c = 0; for (const x of xs) c += x; return c; }
function copy(xs) { return xs.map(x => x); }
function dynamicBound(xs) { const a = xs; let i = 0; while (i < xs.length) { a.push(0); i++; } return i; }
''',
}


@pytest.mark.parametrize("language, name, time", [
    ("python", "alias_growth", "O(n + m)"), ("javascript", "grow", "O(n + m)"), ("javascript", "copy", "O(n)")])
def test_untyped_list_methods_are_conditional_on_a_builtin_list(language, name, time):
    record = result(UNTYPED[language], language, name)
    assert (record["status"], record["time_complexity"]) == ("conditional", time)
    assert any("assumed to be a built-in" in text for text in record["assumptions"])


@pytest.mark.parametrize("language, name", [
    ("python", "dynamic_bound"), ("javascript", "dynamicBound"), ("python", "grows_while_iterating"), ("python", "dict_like")])
def test_the_builtin_list_assumption_never_hides_growth_or_unmodelled_methods(language, name):
    record = result(UNTYPED[language], language, name)
    assert record["time_complexity"] is None and record["unknown_reasons"]


MERGES = {
    "python": '''
def merge(a, b):
    out = []
    i = j = 0
    while i < len(a) and j < len(b):
        if a[i] <= b[j]:
            out.append(a[i])
            i += 1
        else:
            out.append(b[j])
            j += 1
    return out + a[i:] + b[j:]

def sort_with_helper(xs):
    if len(xs) <= 1:
        return xs
    mid = len(xs) // 2
    return merge(sort_with_helper(xs[:mid]), sort_with_helper(xs[mid:]))

def keeps_all_twice(xs):
    if len(xs) <= 1:
        return xs
    mid = len(xs) // 2
    left = keeps_all_twice(xs[:mid])
    right = keeps_all_twice(xs[mid:])
    return left + right + left

def appends_twice(xs):
    if len(xs) <= 1:
        return xs
    mid = len(xs) // 2
    left = appends_twice(xs[:mid])
    right = appends_twice(xs[mid:])
    out = []
    i = 0
    while i < len(left):
        out.append(left[i])
        out.append(left[i])
        i += 1
    out.extend(right)
    return out

def aliased(xs):
    if len(xs) <= 1:
        return xs
    mid = len(xs) // 2
    left = aliased(xs[:mid])
    right = aliased(xs[mid:])
    out = []
    other = out
    i = 0
    while i < len(left):
        other.append(left[i])
        out.append(left[i])
        i += 1
    out.extend(right)
    return out
''',
    "javascript": '''
function mergeSort(a) {
  if (a.length <= 1) return a;
  const mid = Math.floor(a.length / 2);
  const l = mergeSort(a.slice(0, mid));
  const r = mergeSort(a.slice(mid));
  const out = [];
  let i = 0;
  let j = 0;
  while (i < l.length && j < r.length) {
    if (l[i] <= r[j]) { out.push(l[i]); i += 1; } else { out.push(r[j]); j += 1; }
  }
  return out.concat(l.slice(i)).concat(r.slice(j));
}
''',
}
MERGES["typescript"] = MERGES["javascript"].replace("(a)", "(a: number[])")


@pytest.mark.parametrize("language, name", [
    ("python", "sort_with_helper"), ("javascript", "mergeSort"), ("typescript", "mergeSort")])
def test_merge_sort_variants_are_n_log_n_in_every_language(language, name):
    record = result(MERGES[language], language, name)
    assert (record["status"], record["time_complexity"], record["space_complexity"]) == ("estimated", "O(n log n)", "O(n)")


@pytest.mark.parametrize("name", ["keeps_all_twice", "appends_twice", "aliased"])
def test_results_that_may_outgrow_their_input_are_never_sized_by_it(name):
    # keeps_all_twice returns 1.5·|xs| per level, compounding to n^1.585; an asymptotic
    # "O(n) elements" argument would wrongly give O(n log n).
    record = result(MERGES["python"], "python", name)
    assert record["time_complexity"] is None and record["status"] == "unknown"


AMORTIZED = {
    "python": '''
def dfs_late(graph, start):
    seen = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        for nb in graph[node]:
            stack.append(nb)
    return seen

def forgets(graph, start):
    seen = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        for nb in graph[node]:
            stack.append(nb)
        seen.discard(node)
    return seen

def never_marks(graph, start):
    seen = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        for nb in graph[node]:
            stack.append(nb)
    return seen

def nested_push(graph, start, xs):
    seen = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        for nb in graph[node]:
            for x in xs:
                stack.append(nb)
    return seen

class TwoStackQueue:
    def __init__(self):
        self.inbox = []
        self.outbox = []
    def push(self, x):
        self.inbox.append(x)
    def pop(self):
        if not self.outbox:
            while self.inbox:
                self.outbox.append(self.inbox.pop())
        return self.outbox.pop()

def drain(xs):
    q = TwoStackQueue()
    for x in xs:
        q.push(x)
    total = 0
    for _ in xs:
        total += q.pop()
    return total

def then_scan(xs):
    q = TwoStackQueue()
    for x in xs:
        q.push(x)
    q.pop()
    c = 0
    for y in q.outbox:
        c += y
    return c

def empty_set():
    return set()
''',
    "javascript": '''
function dfsLate(graph, start) {
  const seen = new Set();
  const stack = [start];
  while (stack.length > 0) {
    const node = stack.pop();
    if (seen.has(node)) continue;
    seen.add(node);
    for (const nb of graph[node]) stack.push(nb);
  }
  return seen;
}
class Queue2 {
  constructor() { this.inbox = []; this.outbox = []; }
  push(x) { this.inbox.push(x); }
  pop() {
    if (this.outbox.length === 0) { while (this.inbox.length > 0) this.outbox.push(this.inbox.pop()); }
    return this.outbox.pop();
  }
}
function drain(xs) { const q = new Queue2(); for (const x of xs) q.push(x); let t = 0; for (const _ of xs) t += q.pop(); return t; }
''',
}
AMORTIZED["typescript"] = AMORTIZED["javascript"]


@pytest.mark.parametrize("language, name", [("python", "dfs_late"), ("javascript", "dfsLate"), ("typescript", "dfsLate")])
def test_lazy_deletion_dfs_expands_each_vertex_once(language, name):
    record = result(AMORTIZED[language], language, name)
    assert (record["status"], record["time_complexity"]) == ("estimated", "O(n + m)")


@pytest.mark.parametrize("name", ["forgets", "never_marks", "nested_push"])
def test_lazy_deletion_needs_a_monotone_mark_and_one_push_per_edge(name):
    record = result(AMORTIZED["python"], "python", name)
    assert record["time_complexity"] is None


@pytest.mark.parametrize("language", ["python", "javascript", "typescript"])
def test_two_stack_queue_transfers_are_paid_by_the_insertions(language):
    record = result(AMORTIZED[language], language, "drain")
    assert (record["status"], record["time_complexity"]) == ("estimated", "O(n)")
    assert "amortized" in record["cases"]


def test_a_single_dequeue_is_linear_in_the_held_elements_without_aggregate_context():
    record = result(AMORTIZED["python"], "python", "TwoStackQueue.pop")
    assert record["time_complexity"] == "O(n)"
    assert record["dimension_bindings"]["n"].startswith("elements held in instance state")


def test_elements_moved_by_a_transfer_are_counted_in_the_target():
    assert result(AMORTIZED["python"], "python", "then_scan")["time_complexity"] == "O(n)"


def test_empty_constructor_costs_constant_time():
    record = result(AMORTIZED["python"], "python", "empty_set")
    assert (record["status"], record["time_complexity"]) == ("estimated", "O(1)")


def test_dfs_marking_on_pop_with_guarded_reversed_pushes():
    # TaskFlow PR #4 shape: pushes are guarded by the set, but the set is filled on pop.
    source = '''
def dfs_dependencies(graph: dict[str, list[str]], start: str) -> list[str]:
    if start not in graph:
        return []
    visited = set()
    stack = [start]
    order = []
    while stack:
        node = stack.pop()
        if node in visited:
            continue
        visited.add(node)
        order.append(node)
        for neighbor in reversed(graph.get(node, [])):
            if neighbor not in visited:
                stack.append(neighbor)
    return order
'''
    record = result(source, "python", "dfs_dependencies")
    assert (record["status"], record["time_complexity"]) == ("estimated", "O(n + m)")


def test_pr_analysis_identity_follows_the_engine_source():
    from intelligence.algorithms import semantic
    from domain.services import pr_algorithm_intelligence_service as service
    assert service.ANALYSIS_REVISION.endswith(":" + semantic.ENGINE_FINGERPRINT)
    first = semantic._engine_fingerprint()
    assert first == semantic.ENGINE_FINGERPRINT  # deterministic for an unchanged engine


CLOSING = '''
def pair_sum(xs, target):
    i, j = 0, len(xs) - 1
    while i < j:
        s = xs[i] + xs[j]
        if s == target:
            return (i, j)
        if s < target:
            i += 1
        else:
            j -= 1
    return None

def stalls(xs, target):
    i, j = 0, len(xs) - 1
    while i < j:
        if xs[i] + xs[j] < target:
            i += 1
    return None

def retreats(xs, target):
    i, j = 0, len(xs) - 1
    while i < j:
        if xs[i] < target:
            i += 1
        else:
            i -= 1
    return None

def resets_inside(xs, target):
    i, j = 0, len(xs) - 1
    while i < j:
        for x in xs:
            i = 0
        i += 1
    return None

def digits(n):
    total = 0
    while n > 0:
        total += n % 10
        n //= 10
    return total

def grows_condition(xs):
    while len(xs) > 0:
        xs += [1]
    return xs
'''


def test_two_pointers_closing_on_every_path_are_linear():
    assert result(CLOSING, "python", "pair_sum")["time_complexity"] == "O(n)"


@pytest.mark.parametrize("name", ["stalls", "retreats", "resets_inside", "grows_condition"])
def test_two_pointer_and_resize_loops_without_progress_stay_unknown(name):
    assert result(CLOSING, "python", name)["time_complexity"] is None


def test_untyped_value_divided_down_is_logarithmic():
    assert result(CLOSING, "python", "digits")["time_complexity"] == "O(log n)"


@pytest.mark.parametrize("language", ["python", "javascript", "typescript"])
def test_two_stack_queue_moves_add_no_space(language):
    assert result(AMORTIZED[language], language, "drain")["space_complexity"] == "O(n)"
