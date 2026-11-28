"""Closure W1 / AL2-MATH-07, -08, -17: tight recurrence bases, the sorting model and
the output/auxiliary space split.
"""

import ast

import pytest

from intelligence.algorithms.discovery import complexity


def estimate(source):
    node = ast.parse(source).body[0]
    return complexity.estimate(node, node.name)


@pytest.mark.parametrize("calls,expected,root", [
    ("t(n - 1) + t(n - 2)", "O(1.619^n)", "1.6180"),          # golden ratio, rounded up
    ("t(n - 1) + t(n - 2) + t(n - 3)", "O(1.840^n)", "1.8393"),
    ("t(n - 1) + t(n - 1)", "O(2^n)", "2.0000"),               # exact base, not rounded
    ("t(n - 2) + t(n - 2)", "O(1.415^n)", "1.4142"),           # sqrt 2
])
def test_multi_call_decreasing_recurrences_get_the_characteristic_root(calls, expected, root):
    record = estimate(f"def t(n):\n    if n <= 2:\n        return 1\n    return {calls}\n")
    assert record["time_complexity"] == expected and record["space_complexity"] == "O(n)"
    note = next(line for line in record["derivation"] if "characteristic equation" in line)
    assert f"x = {root}" in note
    if expected != "O(2^n)":
        assert "rounded up" in note


def test_the_rounded_base_is_never_below_the_true_root():
    base, exact = complexity._recurrence_base([1, 2])
    assert not exact and abs(base - (1 + 5 ** 0.5) / 2) < 1e-9
    assert float("1.619") >= base


def test_mixed_decreasing_and_dividing_calls_are_labelled_an_upper_bound():
    record = estimate("def t(n):\n    if n <= 1:\n        return 1\n    return t(n - 1) + t(n // 2)\n")
    assert record["time_complexity"] == "O(2^n)"
    assert any("upper bound, not a tight one" in line for line in record["derivation"])


@pytest.mark.parametrize("source", [
    "def f(xs):\n    return sorted(xs)\n",
    "def f(xs):\n    ys = list(xs)\n    ys.sort()\n    return ys\n",
])
def test_every_costed_sort_states_the_sorting_model(source):
    record = estimate(source)
    assert record["time_complexity"] == "O(n log n)"
    assert complexity.SORT_ASSUMPTION in record["assumptions"]


def test_an_uncosted_sort_states_no_model():
    record = estimate("def f(xs):\n    return sorted(make(xs))\n")
    assert record["time_complexity"] is None and complexity.SORT_ASSUMPTION not in record["assumptions"]


@pytest.mark.parametrize("source,output,auxiliary", [
    ("def f(xs):\n    return xs[:]\n", "O(n)", "O(1)"),
    ("def f(xs):\n    out = []\n    for x in xs:\n        out.append(x)\n    return out\n", "O(n)", "O(1)"),
    ("def f(xs):\n    tmp = list(xs)\n    return len(tmp)\n", "O(1)", "O(n)"),
    ("def f(n):\n    memo = {}\n    for i in range(n):\n        memo[i] = i\n    return memo\n", "O(n)", "O(1)"),
    ("def f(xs):\n    tmp = sorted(xs)\n    out = []\n    for x in tmp:\n        out.append(x)\n    return out\n", "O(n)", "O(n)"),
    # A name assigned twice is not treated as the output: both allocations count as auxiliary.
    ("def f(xs):\n    out = xs[:]\n    out = []\n    return out\n", "O(1)", "O(n)"),
    ("def f(a, b):\n    return a + b\n", "O(1)", "O(1)"),
])
def test_space_is_split_into_output_and_auxiliary(source, output, auxiliary):
    split = estimate(source)["space_breakdown"]
    assert (split["output"], split["auxiliary"]) == (output, auxiliary)
    assert split["basis"] == complexity.SPACE_SPLIT_BASIS


@pytest.mark.parametrize("source", [
    "def t(n):\n    if n <= 1:\n        return 1\n    return t(n - 1) + 1\n",       # recursion: not split
    "def f(xs):\n    for x in xs:\n        g(x)\n",                                 # unknown: not split
])
def test_no_split_is_claimed_where_it_is_not_established(source):
    assert "space_breakdown" not in estimate(source)
