"""Closure W1 / I-08: a recurrence is derived only from evidence; otherwise unknown.

The engine derives a recurrence only for a guarded base case on the same parameter
that every self-call strictly shrinks (``p - c`` with c >= 1, ``p // c`` with c >= 2,
or half slices of a collection with a length guard of at least 1). Every other
shape abstains: no decrease, a growing or fractional step, a different argument,
a guard on another variable or in the wrong direction, a call through an alias,
an unshrunk slice, or a self-call under a branch. Python and JavaScript share the
engine (JavaScript through the lowered IR), so both are checked.
"""

import ast
import asyncio

import pytest

from intelligence.algorithms.discovery import complexity
from intelligence.algorithms.discovery.lowered import estimate_lowered
from intelligence.algorithms.discovery.service import discover_sources


def python(source):
    node = ast.parse(source).body[0]
    return complexity.estimate(node, node.name)


def javascript(source):
    report = asyncio.run(discover_sources({"case.js": source}, "repo"))
    return estimate_lowered(report.functions[0].structure.get("semantic_ir"), "javascript")


DERIVED = [
    ("def f(n):\n    if n <= 0:\n        return 0\n    return f(n - 1) + 1\n",
     "function f(n) { if (n <= 0) { return 0; } return f(n - 1) + 1; }", "O(n)", "O(n)"),
    ("def f(n):\n    if n <= 1:\n        return 0\n    return f(n // 2) + 1\n",
     None, "O(log n)", "O(log n)"),
    ("def f(n):\n    if n <= 1:\n        return n\n    return f(n - 1) + f(n - 2)\n",
     "function f(n) { if (n <= 1) { return n; } return f(n - 1) + f(n - 2); }", "O(1.619^n)", "O(n)"),
    ("def f(xs):\n    if len(xs) <= 1:\n        return xs\n    mid = len(xs) // 2\n    return f(xs[:mid]) + f(xs[mid:])\n",
     None, "O(n log n)", "O(n)"),
]


@pytest.mark.parametrize("py,js,time,space", DERIVED)
def test_a_recurrence_with_a_guarded_strict_decrease_is_derived_with_its_evidence(py, js, time, space):
    for record in [python(py)] + ([javascript(js)] if js else []):
        assert (record["time_complexity"], record["space_complexity"]) == (time, space)
        derivation = " ".join(record["derivation"])
        assert "guard" in derivation.lower()
        assert record["assumptions"]


UNSUPPORTED = {
    "growing step": ("def f(n):\n    if n <= 0:\n        return 0\n    return f(n + 1)\n",
                     "function f(n) { if (n <= 0) { return 0; } return f(n + 1); }"),
    "no decrease": ("def f(n):\n    if n <= 0:\n        return 0\n    return f(n - 0)\n",
                    "function f(n) { if (n <= 0) { return 0; } return f(n - 0); }"),
    "fractional step": ("def f(n):\n    if n <= 0:\n        return 0\n    return f(n - 0.5)\n", None),
    "another argument shrinks": ("def f(n, m):\n    if n <= 0:\n        return 0\n    return f(m - 1, m)\n",
                                 "function f(n, m) { if (n <= 0) { return 0; } return f(m - 1, m); }"),
    "guard on another variable": ("def f(n, k=0):\n    if k <= 0:\n        return 0\n    return f(n - 1)\n", None),
    "guard in the wrong direction": ("def f(n):\n    if n >= 100:\n        return 0\n    return f(n - 1)\n",
                                     "function f(n) { if (n >= 100) { return 0; } return f(n - 1); }"),
    "call through an alias": ("def f(n):\n    g = f\n    if n <= 0:\n        return 0\n    return g(n - 1)\n", None),
    "length guard below one": ("def f(xs):\n    if len(xs) <= 0:\n        return xs\n    mid = len(xs) // 2\n"
                               "    return f(xs[:mid]) + f(xs[mid:])\n", None),
    "unshrunk slice": ("def f(xs):\n    if len(xs) <= 1:\n        return xs\n    mid = len(xs) // 2\n"
                       "    return f(xs[:]) + f(xs[mid:])\n", None),
    "self-call under a branch": ("def f(xs):\n    if len(xs) <= 1:\n        return xs\n    mid = len(xs) // 2\n"
                                 "    if xs[0]:\n        return f(xs[:mid])\n    return f(xs[mid:])\n", None),
}


@pytest.mark.parametrize("case", UNSUPPORTED)
def test_an_unestablished_decrease_is_unknown_not_guessed(case):
    py, js = UNSUPPORTED[case]
    for record in [python(py)] + ([javascript(js)] if js else []):
        assert record["status"] == "unknown" and record["time_complexity"] is None
        assert record["confidence"] == "none" and record["unknown_reasons"]


def test_a_multi_call_recurrence_is_reported_as_an_upper_bound_with_its_depth():
    # T(n) = T(n-1) + T(n//2): the engine bounds the call tree by 2^n with depth n.
    # This is a sound upper bound, not a tight one; the derivation states the depth.
    record = python("def f(n):\n    if n <= 1:\n        return 1\n    return f(n - 1) + f(n // 2)\n")
    assert record["time_complexity"] == "O(2^n)" and record["space_complexity"] == "O(n)"
    assert any("depth is bounded by n" in line for line in record["derivation"])
