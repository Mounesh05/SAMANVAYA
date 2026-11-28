"""Closure W1 / I-04, SEM-06: every call edge carries an explicit resolution state.

RESOLVED_STATIC names a single target the bindings prove; POSSIBLE_TARGETS lists
candidates (dynamic dispatch, several definitions); EXTERNAL marks builtins and
modules outside the snapshot; UNRESOLVED covers everything else. No lexical
match is presented as more than it proves. Real discovery, no execution.
"""

import asyncio

import pytest

from intelligence.algorithms.compatibility import provisional_relationships
from intelligence.algorithms.discovery.service import discover_sources


def call_of(sources, caller, target):
    report = asyncio.run(discover_sources(sources, "fixture", "revision"))
    function = next(f for f in report.functions if f.qualified_name == caller)
    return report, next(c for c in function.calls if c["target"] == target)


CASES = [
    ({"m.py": "def g(v):\n    return v\n\ndef f(x):\n    return g(x)\n"}, "f", "g", "RESOLVED_STATIC"),
    ({"m.py": "def g(v):\n    return v\n\ng = len\n\ndef f(x):\n    return g(x)\n"}, "f", "g", "UNRESOLVED"),
    ({"m.py": "def g(v):\n    return v\n\ndef g(v):\n    return 2\n\ndef f(x):\n    return g(x)\n"}, "f", "g", "POSSIBLE_TARGETS"),
    ({"m.py": "def f(g, x):\n    return g(x)\n"}, "f", "g", "UNRESOLVED"),
    # A local bound once to a discovered lambda has exactly one target.
    ({"m.py": "def g(v):\n    return v\n\ndef f(x):\n    g = lambda v: v\n    return g(x)\n"}, "f", "g", "RESOLVED_STATIC"),
    ({"m.py": "def f(x):\n    def inner(v):\n        return v\n    return inner(x)\n"}, "f", "inner", "RESOLVED_STATIC"),
    ({"m.py": "def f(x):\n    def a(v):\n        return v\n    def b(v):\n        return a(v)\n    return b(x)\n"},
     "f.b", "a", "RESOLVED_STATIC"),
    ({"m.py": "def f(x):\n    def a(v):\n        return v\n    a = len\n    return a(x)\n"}, "f", "a", "UNRESOLVED"),
    ({"m.py": "def f(x):\n    return len(x)\n"}, "f", "len", "EXTERNAL"),
    ({"m.py": "import heapq\n\ndef f(x):\n    return heapq.heappop(x)\n"}, "f", "heapq.heappop", "EXTERNAL"),
    ({"a.py": "def g(v):\n    return v\n", "b.py": "from a import g as h\n\ndef f(x):\n    return h(x)\n"},
     "f", "h", "RESOLVED_STATIC"),
    ({"a.py": "def g(v):\n    return v\n\ng = len\n", "b.py": "from a import g\n\ndef f(x):\n    return g(x)\n"},
     "f", "g", "UNRESOLVED"),
    ({"a.py": "def k(v):\n    return v\n", "b.py": "from a import g\n\ndef f(x):\n    return g(x)\n"}, "f", "g", "UNRESOLVED"),
    ({"m.py": "def g(v):\n    return v\n\nglobals()['g'] = len\n\ndef f(x):\n    return g(x)\n"}, "f", "g", "UNRESOLVED"),
    ({"m.py": "class A:\n    def run(self):\n        return self.step()\n    def step(self):\n        return 1\n\n"
              "class B(A):\n    def step(self):\n        return 2\n"}, "A.run", "self.step", "POSSIBLE_TARGETS"),
    ({"m.py": "class A:\n    def step(self):\n        return 1\n\nclass B(A):\n    def run(self):\n        return self.step()\n"},
     "B.run", "self.step", "POSSIBLE_TARGETS"),
    # Class scope is not visible inside a method.
    ({"m.py": "class A:\n    def helper(self):\n        return 1\n    def run(self):\n        return helper()\n"},
     "A.run", "helper", "UNRESOLVED"),
    ({"m.py": "def f(o):\n    return o.go()\n"}, "f", "o.go", "UNRESOLVED"),
    ({"m.ts": "export function twice(v) { return v * 2; }\nexport const apply = v => twice(v);"}, "apply", "twice", "RESOLVED_STATIC"),
    ({"m.ts": "class A { m() { return this.n(); } n() { return 1; } }\nclass B extends A { n() { return 2; } }"},
     "A.m", "this.n", "POSSIBLE_TARGETS"),
    ({"m.ts": "let g = (v) => v;\ng = (v) => 2;\nexport function f(x) { return g(x); }"}, "f", "g", "UNRESOLVED"),
    ({"m.ts": "import {sortBy} from 'lodash';\nexport function f(x) { return sortBy(x); }"}, "f", "sortBy", "EXTERNAL"),
    ({"m.ts": "export function f(x) { return Math.max(x, 1); }"}, "f", "Math.max", "EXTERNAL"),
    ({"m.js": "function g(v) { return v; }\neval('g = null');\nfunction f(x) { return g(x); }"}, "f", "g", "UNRESOLVED"),
]


@pytest.mark.parametrize("sources,caller,target,state", CASES)
def test_each_call_edge_has_an_explicit_resolution_state(sources, caller, target, state):
    _, call = call_of(sources, caller, target)
    assert call["resolution"] == state, call
    assert call["resolution_reason"]
    assert bool(call["resolved_function_id"]) == (state == "RESOLVED_STATIC")
    assert bool(call["possible_function_ids"]) == (state == "POSSIBLE_TARGETS")
    assert (call["external_module"] is not None) == (state == "EXTERNAL")


def test_possible_targets_list_every_override_and_are_never_presented_as_one_target():
    report, call = call_of(CASES[14][0], "A.run", "self.step")
    steps = {f.function_id for f in report.functions if f.name == "step"}
    assert set(call["possible_function_ids"]) == steps and len(steps) == 2
    assert all(c["resolution"] == "POSSIBLE_TARGETS"
               for f in report.functions if f.name == "step" for c in f.callers)


def test_a_dispatch_call_site_is_not_evidence_that_two_overrides_are_one_function():
    report, _ = call_of(CASES[14][0], "A.run", "self.step")
    records = {"functions": [{**f.model_dump(), "task_hypotheses": [], "evidence": []}
                             for f in report.functions if f.name == "step"]}
    a, b = records["functions"]
    # Before SEM-06 the shared dispatch site alone paired the overrides as PROVISIONAL.
    assert provisional_relationships({"functions": [a]}, {"functions": [b]}, "r1", "r2") == []


def test_test_evidence_links_only_through_statically_resolved_calls():
    sources = {"m.py": "def g(v):\n    return v\n\ndef g(v):\n    return 2\n",
               "tests/test_m.py": "from m import g\ndef test_g():\n    assert g(1) == 1\n"}
    report = asyncio.run(discover_sources(sources, "fixture", "revision"))
    assert not any(e.kind == "test_expectation" for f in report.functions if f.name == "g" for e in f.evidence)
