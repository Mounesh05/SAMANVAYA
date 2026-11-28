"""Closure W1: dimension provenance, normal form, generic loop progress and space.

Expected bounds are derived by hand from each source under the documented unit-cost
model (closure spec 01_SEMANTIC_ARCHITECTURE, "Required tests" 1-10, and goldens
G-05, G-06, G-12, G-13, G-17, G-18). They are not copied from analyzer output.
No source is executed.
"""

import ast
import textwrap

import pytest

from intelligence.algorithms.discovery import complexity


def estimate(source, name="f", annotations=None):
    tree = ast.parse(textwrap.dedent(source))
    node = next(n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    return complexity.estimate(node, name, facts=(), parameter_annotations=annotations or {})


# --------------------------------------------------------------------------- #
# Spurious and genuine dimensions (I-07)
# --------------------------------------------------------------------------- #

def test_only_the_heap_input_controls_work_so_no_unused_dimension_appears():
    record = estimate("""
        import heapq
        def f(n, items):
            heap = list(items)
            heapq.heapify(heap)
            out = []
            while heap:
                out.append(heapq.heappop(heap))
            return out
        """)
    assert record["dimension_bindings"] == {"n": "items"}  # the parameter named n is unused
    assert record["time_complexity"] == "O(n log n)"


def test_independent_scans_keep_both_dimensions():
    record = estimate("""
        def f(a, b):
            t = 0
            for x in a:
                t += x
            for y in b:
                t += y
            return t
        """)
    assert record["time_complexity"] == "O(n + m)"
    assert record["dimension_bindings"] == {"n": "a", "m": "b"}


def test_a_real_preprocessing_scan_is_kept_beside_the_sort():
    record = estimate("""
        def f(a, b):
            s = 0
            for x in a:
                s += x
            return sorted(b), s
        """)
    assert record["time_complexity"] == "O(n + m log m)"
    # sorted(b) materializes a new list of m elements.
    assert record["space_complexity"] == "O(m)"


def test_an_unused_parameter_never_becomes_a_dimension():
    record = estimate("def f(a, b):\n    return sorted(b)\n")
    assert record["dimension_bindings"] == {"n": "b"}
    assert record["time_complexity"] == "O(n log n)"
    assert record["space_complexity"] == "O(n)"


def test_an_unknown_relation_between_dimensions_is_not_assumed():
    record = estimate("def f(a, b):\n    for x in a:\n        for y in b:\n            pass\n")
    assert record["time_complexity"] == "O(n·m)"


def test_repeated_sorting_is_written_in_normal_form():
    record = estimate("""
        def f(n, tasks):
            remaining = list(tasks)
            out = []
            while remaining:
                remaining.sort()
                out.append(remaining.pop(0))
            return out
        """)
    assert record["dimension_bindings"] == {"n": "tasks"}
    assert record["time_complexity"] == "O(n² log n)"


def test_a_custom_method_with_unknown_cost_is_not_assumed_constant():
    record = estimate("def f(xs, helper):\n    for x in xs:\n        helper.process(x)\n")
    assert record["time_complexity"] is None
    assert record["space_complexity"] is None  # the method may allocate


def test_recursion_with_uncertain_shrink_has_no_confident_recurrence():
    record = estimate("def f(xs):\n    if not xs:\n        return 0\n    return f(g(xs))\n")
    assert record["status"] == "unknown"
    assert record["time_complexity"] is None


@pytest.mark.parametrize("left,right,expected", [
    (complexity.D("n"), ("mul", complexity.D("n"), complexity.LOG(complexity.D("n"))), "n² log n"),
    (complexity.D("n"), complexity.D("m"), "n·m"),
    (("pow", complexity.D("n"), 2), complexity.D("n"), "n³"),
    (complexity.LOG(complexity.D("n")), complexity.LOG(complexity.D("n")), "log n^2"),
])
def test_products_merge_only_identical_bases(left, right, expected):
    assert complexity.render(complexity.MUL(left, right)) == expected


def test_product_normal_form_is_independent_of_operand_order():
    n, log_n = complexity.D("n"), complexity.LOG(complexity.D("n"))
    one = complexity.MUL(n, complexity.MUL(n, log_n))
    other = complexity.MUL(complexity.MUL(log_n, n), n)
    assert complexity.render(one) == complexity.render(other) == "n² log n"


# --------------------------------------------------------------------------- #
# Shadowed builtins (golden G-13)
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("source", [
    "def f(xs):\n    sorted = lambda v: v\n    return sorted(xs)\n",
    "def f(sorted, xs):\n    return sorted(xs)\n",
    "def f(xs):\n    from mylib import sorted\n    return sorted(xs)\n",
])
def test_a_rebound_builtin_never_receives_the_builtin_cost(source):
    record = estimate(source)
    assert record["time_complexity"] is None


# --------------------------------------------------------------------------- #
# Generic loop progress (goldens G-05, G-06 and counter loops)
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("update", ["n = n // 2", "n //= 2", "n >>= 1", "n = n >> 1"])
def test_halving_a_counter_takes_logarithmic_trips(update):
    record = estimate(f"def f(n):\n    c = 0\n    while n > 1:\n        {update}\n        c += 1\n    return c\n")
    assert record["time_complexity"] == "O(log n)"


def test_dividing_by_one_makes_no_progress_so_no_bound_is_claimed():
    record = estimate("def f(n):\n    while n > 1:\n        n = n / 1\n    return n\n")
    assert record["time_complexity"] is None


BINARY_SEARCH = """
def f(xs, t):
    lo = 0
    hi = len(xs) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if xs[mid] == t:
            return mid
        if xs[mid] < t:
            lo = mid + 1
        else:
            hi = mid - 1
    return -1
"""


def test_a_shrinking_interval_takes_logarithmic_trips():
    record = estimate(BINARY_SEARCH)
    assert record["time_complexity"] == "O(log n)"
    assert record["space_complexity"] == "O(1)"


@pytest.mark.parametrize("broken,reason", [
    ("lo = mid + 1", "lo = mid"),           # lo = mid with lo <= hi can repeat forever
    ("hi = mid - 1", "hi = mid"),           # hi = mid with <= can repeat forever
    ("lo = mid + 1", "lo = lo + 1"),        # a linear step is not halving
])
def test_an_interval_update_that_can_stall_is_not_bounded_logarithmically(broken, reason):
    record = estimate(BINARY_SEARCH.replace(broken, reason, 1))
    assert record["time_complexity"] != "O(log n)"


def test_a_path_that_moves_neither_end_blocks_the_bound():
    source = BINARY_SEARCH.replace("        else:\n            hi = mid - 1\n", "")
    assert estimate(source)["time_complexity"] is None


MERGE_STEP = """
def f(a, b):
    out = []
    i = 0
    j = 0
    while i < len(a) and j < len(b):
        if a[i] <= b[j]:
            out.append(a[i])
            i += 1
        else:
            out.append(b[j])
            j += 1
    return out
"""


def test_two_counters_stepping_on_every_path_are_bounded_by_both_lengths():
    record = estimate(MERGE_STEP)
    assert record["time_complexity"] == "O(n + m)"
    assert record["space_complexity"] == "O(n + m)"


@pytest.mark.parametrize("old,new", [
    ("            j += 1\n", "            pass\n"),        # a path that never advances
    ("            i += 1\n", "            i -= 1\n"),      # a counter moved back
    ("            j += 1\n", "            j += 1\n            a.append(0)\n"),  # bound grows
])
def test_counter_loops_without_monotone_progress_are_not_bounded(old, new):
    record = estimate(MERGE_STEP.replace(old, new, 1), annotations={"a": "list[int]", "b": "list[int]"})
    assert record["time_complexity"] is None


# --------------------------------------------------------------------------- #
# Space (goldens G-12, G-17, G-18)
# --------------------------------------------------------------------------- #

def test_memoized_states_in_a_local_mapping_take_linear_space():
    record = estimate("def f(n):\n    memo = {}\n    for i in range(n):\n        memo[i] = memo.get(i - 1, 0) + 1\n"
                      "    return memo\n")
    assert (record["time_complexity"], record["space_complexity"]) == ("O(n)", "O(n)")


def test_in_place_list_writes_do_not_count_as_growth():
    record = estimate("def f(xs: list):\n    for i in range(len(xs)):\n        xs[i] = 0\n",
                      annotations={"xs": "list[int]"})
    assert record["space_complexity"] == "O(1)"


def test_an_unknown_callback_has_no_claimed_time_or_space():
    record = estimate("def f(xs, cb):\n    for x in xs:\n        cb(x)\n")
    assert record["time_complexity"] is None and record["space_complexity"] is None


def test_lazy_iterators_allocate_nothing():
    record = estimate("def f(xs):\n    t = 0\n    for x in reversed(xs):\n        t += x\n    return t\n")
    assert record["space_complexity"] == "O(1)"


@pytest.mark.parametrize("terms,expected", [
    ((complexity.LOG(complexity.D("n")), complexity.D("n")), "n"),
    ((complexity.LOG(complexity.D("m")), complexity.D("n")), "log m + n"),     # different dimension: kept
    ((complexity.MUL(complexity.D("n"), complexity.LOG(complexity.D("n"))), ("pow", complexity.D("n"), 2)), "n²"),
    ((complexity.MUL(complexity.D("n"), complexity.LOG(complexity.D("n"))), complexity.D("n")), "n log n"),
])
def test_a_logarithm_is_absorbed_only_by_its_own_dimension(terms, expected):
    assert complexity.render(complexity.ADD(*terms)) == expected


MERGE_SORT = """
def ms(xs):
    if len(xs) <= 1:
        return xs
    mid = len(xs) // 2
    left = ms(xs[:mid])
    right = ms(xs[mid:])
    out = []
    i = j = 0
    while i < len(left) and j < len(right):
        if left[i] <= right[j]:
            out.append(left[i])
            i += 1
        else:
            out.append(right[j])
            j += 1
    out.extend(left[i:])
    out.extend(right[j:])
    return out
"""


def test_halving_recursion_with_linear_merge_is_n_log_n_and_conditional():
    record = estimate(MERGE_SORT, "ms")
    assert (record["time_complexity"], record["space_complexity"]) == ("O(n log n)", "O(n)")
    assert record["conditional"] is True and record["conditional_on"]
    assert record["confidence"] == "low"


def test_halving_recursion_with_constant_work_is_linear():
    source = ("def total(xs):\n    if len(xs) <= 1:\n        return 0\n    mid = len(xs) // 2\n"
              "    a = total(xs[:mid])\n    b = total(xs[mid:])\n    return a\n")
    # Slicing copies n elements per frame, so f(n) = n and T(n) = n log n.
    assert estimate(source, "total")["time_complexity"] == "O(n log n)"


@pytest.mark.parametrize("old,new", [
    ("if len(xs) <= 1:", "if not xs:"),                    # len 1 would recurse on xs[0:] forever
    ("mid = len(xs) // 2", "mid = len(xs) - 1"),           # not a midpoint
    ("right = ms(xs[mid:])", "right = ms(xs)"),            # no shrink
    ("left = ms(xs[:mid])", "left = ms(xs[:mid])\n    xs = right_of(xs)"),  # parameter rebound
])
def test_divide_and_conquer_without_proven_shrink_abstains(old, new):
    record = estimate(MERGE_SORT.replace(old, new, 1), "ms")
    assert record["time_complexity"] is None


def test_a_proven_derived_size_shares_its_dimension():
    # I-07 required test 5: `ys` is a fresh copy of `xs` that only shrinks, so its
    # size is bounded by n and the two scans simplify to O(n).
    record = estimate("""
        def f(xs):
            ys = list(xs)
            ys.sort()
            t = 0
            for y in ys:
                t += y
            for x in xs:
                t += x
            return t
        """)
    assert record["time_complexity"] == "O(n log n)"
    assert record["dimension_bindings"] == {"n": "xs"}


def test_an_unproven_relation_keeps_two_dimensions():
    # A collection from an unknown call is not assumed to have the input's size.
    record = estimate("def f(xs, make):\n    ys = make(xs)\n    t = 0\n    for y in ys:\n        t += y\n"
                      "    for x in xs:\n        t += x\n    return t\n")
    assert record["time_complexity"] is None or "m" in record["time_complexity"]


def test_nested_comprehensions_allocate_one_inner_list_per_outer_element():
    # Held-out H04: n lists of m products each (counterexample REC-02D for space).
    record = estimate("def f(xs, ys):\n    return [[a * b for b in ys] for a in xs]\n")
    assert (record["time_complexity"], record["space_complexity"]) == ("O(m·n)", "O(m·n)")


def test_an_assigned_comprehension_still_counts_its_inner_allocations():
    record = estimate("def f(xs, ys):\n    grid = [[a for b in ys] for a in xs]\n    return grid\n")
    assert record["space_complexity"] == "O(n·m)"


def test_interval_ends_initialised_by_tuple_assignment():
    # Held-out H21: lower-bound search with `hi = mid` under a strict test.
    record = estimate("def f(xs):\n    lo, hi = 0, len(xs)\n    while lo < hi:\n        mid = (lo + hi) // 2\n"
                      "        if xs[mid] < 0:\n            lo = mid + 1\n        else:\n            hi = mid\n    return lo\n")
    assert record["time_complexity"] == "O(log n)"


def test_products_join_dimensions_before_logarithms():
    n, m = complexity.D("n"), complexity.D("m")
    assert complexity.render(complexity.MUL(n, complexity.MUL(m, complexity.LOG(m)))) == "n·m log m"


def test_iterating_an_element_binds_its_length_not_its_magnitude():
    # Held-out H22: the inner loop runs over each row, so m is the longest row.
    record = estimate("def f(grid):\n    t = 0\n    for row in grid:\n        for cell in row:\n            t += cell\n    return t\n")
    assert record["time_complexity"] == "O(n·m)"
    assert record["dimension_bindings"]["m"] == "grid:maximum element length"


def test_an_elements_magnitude_and_length_are_independent_dimensions():
    record = estimate("def f(xs):\n    s = 0\n    for x in xs:\n        for j in range(x):\n            s += j\n"
                      "        for y in x:\n            s += y\n    return s\n")
    assert record["time_complexity"] == "O(n·(m + p))"
    assert set(record["dimension_bindings"].values()) == {
        "xs", "xs:maximum element magnitude", "xs:maximum element length"}


def test_an_unknown_receiver_is_named_in_the_reason():
    record = estimate('def f(parts):\n    return "".join(parts)\n')
    assert record["time_complexity"] is None
    assert "''.join" in record["unknown_reasons"][0]
