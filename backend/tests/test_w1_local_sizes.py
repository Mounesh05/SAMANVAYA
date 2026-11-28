"""Closure W1 / SEM-08: a local collection is never reported as an input dimension.

Before this, a list the function builds itself (``items``) was bound as if it were
an input ("O(n·m), m: items"). A local's size is now derived from its single
top-level binding plus every growth site times the trips around it, or the bound
is unknown. Expected bounds are derived by hand.
"""

import ast
import textwrap

import pytest

from intelligence.algorithms.discovery import complexity


def estimate(source, name="f"):
    node = ast.parse(textwrap.dedent(source)).body[0]
    return complexity.estimate(node, name, facts=(), parameter_annotations={})


@pytest.mark.parametrize("source,time,bindings", [
    # Held-out H03 written without the class: n appends, then n pops from the front.
    ("def f(xs):\n    items = []\n    for x in xs:\n        items.append(x)\n    out = []\n    for x in xs:\n"
     "        out.append(items.pop(0))\n    return out\n", "O(n²)", {"n": "xs"}),
    ("def f(xs):\n    items = []\n    for x in xs:\n        items.append(x)\n    t = 0\n    for y in items:\n"
     "        t += y\n    return t\n", "O(n)", {"n": "xs"}),
    # Linear membership in a list built from xs, once per element of ys.
    ("def f(xs, ys):\n    seen = []\n    for x in xs:\n        seen.append(x)\n    c = 0\n    for y in ys:\n"
     "        if y in seen:\n            c += 1\n    return c\n", "O(m·n)", {"n": "xs", "m": "ys"}),
    # Growth inside a comprehension is multiplied by its cardinality: seen holds at most n
    # entries. Under the stated hashing model (D-W1-10) each set test and add is expected O(1),
    # so the n tests are O(n) and the sort of up to n kept values dominates: O(n log n).
    ("def f(values):\n    seen = set()\n    kept = [v for v in values if v not in seen and not seen.add(v)]\n"
     "    return sorted(kept)\n", "O(n log n)", {"n": "values"}),
    ("def f(xs):\n    k = len(xs)\n    s = 0\n    for i in range(k):\n        s += i\n    return s\n", "O(n)", {"n": "xs"}),
])
def test_local_sizes_are_derived_in_input_dimensions(source, time, bindings):
    record = estimate(source)
    assert record["time_complexity"] == time
    assert record["dimension_bindings"] == bindings


@pytest.mark.parametrize("source,reason", [
    # An alias can grow the list without a visible growth site on its name.
    ("def f(xs):\n    t = []\n    u = t\n    for x in xs:\n        u.append(x)\n    s = 0\n    for v in t:\n        s += v\n    return s\n",
     None),
    # A worklist whose growth depends on its own size has no derived bound.
    ("def f(xs):\n    t = [0]\n    while t:\n        v = t.pop()\n        if v < 5:\n            t.append(v + 1)\n    return 0\n", None),
    ("def f(xs):\n    t = []\n    for x in xs:\n        t = t + [x]\n    s = 0\n    for v in t:\n        s += v\n    return s\n",
     "not bound once"),
    ("from lib import fill\n\ndef f(xs):\n    t = []\n    fill(t)\n    s = 0\n    for v in t:\n        s += v\n    return s\n", None),
    ("def f(xs):\n    t = []\n    def add(v):\n        t.append(v)\n    for x in xs:\n        add(x)\n    for v in t:\n        pass\n    return 0\n",
     None),
])
def test_underivable_local_sizes_abstain(source, reason):
    tree = ast.parse(source)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "f")
    record = complexity.estimate(node, "f", facts=(), parameter_annotations={})
    assert record["time_complexity"] is None
    assert not any(label in {"t", "u"} for label in record["dimension_bindings"].values())
    if reason:
        assert any(reason in r for r in record["unknown_reasons"]), record["unknown_reasons"]


def test_no_bound_names_a_local_as_a_dimension():
    record = estimate("def f(xs):\n    rows = [[x] for x in xs]\n    s = 0\n    for r in rows:\n        for c in r:\n"
                      "            s += c\n    return s\n")
    # Elements of a local have no derived size, so no letter may stand for 'rows'.
    assert record["time_complexity"] is None
    assert all(not str(label).startswith("rows") for label in record["dimension_bindings"].values())
