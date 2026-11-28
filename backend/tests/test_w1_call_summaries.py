"""Closure W1 / I-04, I-05: calls to module-level helpers are costed from their bodies.

A bare-name call resolves only to a synchronous, undecorated top-level function
bound exactly once in the module (state ``resolved_local``). Its body is costed
with each parameter bound to the size of the caller's argument. Everything the
summary cannot justify abstains with a reason, and a free name whose body is not
visible no longer counts as allocation-free. Cases run through real discovery
and the report path; no source is executed.
"""

import asyncio
import ast

import pytest

from domain.services.pr_algorithm_intelligence_service import static_findings
from intelligence.algorithms.discovery import complexity
from intelligence.algorithms.discovery.service import discover_sources


def cost(source, name="f"):
    report = asyncio.run(discover_sources({"m.py": source}, "fixture", "revision"))
    function = next(f for f in report.functions if f.name == name)
    return static_findings({**function.model_dump(), "language": "python"}, source)["complexity"]


ROWSUM = "def rowsum(r):\n    t = 0\n    for c in r:\n        t += c\n    return t\n\n"
LINEAR = "def g(ys):\n    t = 0\n    for y in ys:\n        t += y\n    return t\n\n"


@pytest.mark.parametrize("source,time,space,bindings", [
    # Held-out H01: a constant-cost helper inside a loop.
    ("def g(v):\n    return v * 2\n\ndef f(xs):\n    s = 0\n    for x in xs:\n        s += g(x)\n    return s\n",
     "O(n)", "O(1)", {"n": "xs"}),
    # Held-out H02: a linear helper over another argument, called once per element.
    (LINEAR + "def f(xs, ys):\n    s = 0\n    for x in xs:\n        s += g(ys)\n    return s\n",
     "O(n·m)", "O(1)", {"n": "xs", "m": "ys"}),
    # A loop element passed to a helper keeps its input-level meaning.
    (ROWSUM + "def f(grid):\n    s = 0\n    for row in grid:\n        s += rowsum(row)\n    return s\n",
     "O(n·m)", "O(1)", {"n": "grid", "m": "grid:maximum element length"}),
    # Helpers calling helpers are summarised transitively.
    (LINEAR.replace("def g", "def h") + "def g(ys):\n    return h(ys) + h(ys)\n\n"
     "def f(xs, ys):\n    s = 0\n    for x in xs:\n        s += g(ys)\n    return s\n",
     "O(n·m)", "O(1)", {"n": "xs", "m": "ys"}),
    # A helper's allocation that the caller retains is charged per call.
    ("def g(ys):\n    return list(ys)\n\ndef f(xs, ys):\n    out = []\n    for x in xs:\n        out.append(g(ys))\n    return out\n",
     "O(n·m)", "O(n·m)", {"n": "xs", "m": "ys"}),
])
def test_a_resolved_helper_is_costed_from_its_body(source, time, space, bindings):
    record = cost(source)
    assert (record["time_complexity"], record["space_complexity"]) == (time, space)
    assert record["dimension_bindings"] == bindings
    assert any("is costed with each parameter bound to the size of its argument" in n for n in record["derivation"])


@pytest.mark.parametrize("source,reason", [
    ("def g(ys):\n    ys.append(1)\n    return 0\n\ndef f(xs, ys):\n    for x in xs:\n        g(ys)\n    return ys\n",
     "may modify an argument"),
    ("def h(ys):\n    ys.append(0)\n    return 0\n\ndef g(ys):\n    return h(ys)\n\n"
     "def f(xs, ys):\n    s = 0\n    for x in xs:\n        s += g(ys)\n    return s\n", "may modify an argument"),
    ("def g(v):\n    return v\n\ng = len\n\ndef f(xs):\n    s = 0\n    for x in xs:\n        s += g(x)\n    return s\n",
     "call to 'g'"),
    ("def g(n):\n    return f(n - 1)\n\ndef f(n):\n    if n <= 0:\n        return 0\n    return g(n)\n", "call to 'f'"),
    ("TABLE = [1, 2, 3]\n\ndef g(v):\n    t = 0\n    for y in TABLE:\n        t += y\n    return t\n\n"
     "def f(xs):\n    s = 0\n    for x in xs:\n        s += g(x)\n    return s\n", "none of its arguments determines"),
    ("def g(v):\n    return v\n\ndef f(xs):\n    s = 0\n    for x in xs:\n        s += g(v=x)\n    return s\n",
     "does not bind every parameter positionally"),
    ("def g(v):\n    v = [v]\n    return v\n\ndef f(xs):\n    return g(xs)\n", "rebinds its parameter"),
    ("def g(v):\n    return [w for w in v]\n\ndef f(xs):\n    return g(xs)\n", None),
    ("def g(v):\n    yield v\n\ndef f(xs):\n    return g(xs)\n", "generator"),
    ("import functools\n\n@functools.cache\ndef g(v):\n    return v\n\ndef f(xs):\n    return g(xs)\n", "call to 'g'"),
    ("def g(v):\n    return v\n\nglobals()['g'] = len\n\ndef f(xs):\n    return g(xs)\n", "call to 'g'"),
])
def test_calls_a_summary_cannot_justify_abstain(source, reason):
    record = cost(source)
    if reason is None:  # a comprehension is a nested scope in the IR, but costs normally
        assert record["time_complexity"] == "O(n)"
        return
    assert record["time_complexity"] is None
    assert any(reason in r for r in record["unknown_reasons"]), record["unknown_reasons"]


def test_an_unresolved_free_name_is_not_treated_as_allocation_free():
    # Before closure W1 this reported space O(1) for a helper whose body is not visible.
    record = cost("from lib import helper\n\ndef f(xs):\n    return helper(xs)\n")
    assert record["space_complexity"] is None
    assert any("call to 'helper'" in r for r in record["unknown_reasons"])


def test_builtins_and_the_function_itself_stay_resolved():
    record = cost("def f(xs):\n    return max(xs) + len(xs)\n")
    assert (record["time_complexity"], record["space_complexity"]) == ("O(n)", "O(1)")
    assert cost("def fib(n):\n    if n <= 1:\n        return n\n    return fib(n - 1) + fib(n - 2)\n", "fib")[
        "space_complexity"] == "O(n)"


def test_resolution_is_limited_to_single_plain_top_level_definitions():
    tree = ast.parse("def a(): pass\n\ndef b(): pass\nb = 1\n\nif True:\n    def c(): pass\n\n"
                     "@dec\ndef d(): pass\n\nasync def e(): pass\n\ndef g():\n    global a\n")
    assert set(complexity.resolvable_functions(tree)) == {"g"}
    assert complexity.resolvable_functions(ast.parse("def a(): pass\nexec('a = 1')\n")) == {}


def test_a_method_on_a_literal_or_computed_receiver_has_unknown_space():
    # Held-out H13: str.join allocates the joined string; there is no string-length model.
    record = cost('def f(parts):\n    return "".join(parts)\n')
    assert record["space_complexity"] is None
