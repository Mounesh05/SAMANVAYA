"""Closure W1 / I-12, SEM-02 and SEM-03: one flow IR and one analysis for every language.

The Python and JS/TS front ends lower functions into the versioned flow IR; a
single analysis validates it, builds the CFG (short-circuit conditions as
edges), checks the graph's invariants, and computes reaching definitions and
conservative may-alias effects. Equivalent functions must give equal
observations; anything the IR or the effect contracts do not cover is reported
as partial or unknown. Real discovery (Python AST and the pinned TypeScript
parser); nothing is executed.
"""

import asyncio
import copy

import pytest

from intelligence.algorithms.discovery.control_flow import (
    FLOW_IR_VERSION, analyze, observations, python_statements, validate_graph, validate_ir)
from intelligence.algorithms.discovery.service import discover_sources


def flow(path, source, name=None):
    report = asyncio.run(discover_sources({path: source}, "fixture", "revision"))
    functions = [f for f in report.functions if name is None or f.name == name]
    return functions[0].structure["control_flow"]


def block(result, op_id):
    return next(b for b in result["blocks"] if b["op_id"] == op_id)


# --- SEM-02: cross-language conformance ------------------------------------------------

CONFORMANCE = {
    "branches, short circuit, early return": (
        "def f(x, y):\n    v = x\n    if x and not y:\n        v = y\n    elif x or y:\n        return y\n    return v\n",
        "function f(x, y) {\n  let v = x;\n  if (x && !y) {\n    v = y;\n  } else if (x || y) {\n    return y;\n  }\n  return v;\n}\n",
        "function f(x: number, y: number): number {\n  let v = x;\n  if (x && !y) {\n    v = y;\n  } else if (x || y) {\n"
        "    return y;\n  }\n  return v;\n}\n"),
    "while loop, continue, break": (
        "def f(xs, k):\n    i = 0\n    total = 0\n    while i < k:\n        i += 1\n        if i == 3:\n            continue\n"
        "        if total > 10:\n            break\n        total += i\n    return total\n",
        "function f(xs, k) {\n  let i = 0;\n  let total = 0;\n  while (i < k) {\n    i += 1;\n    if (i === 3) {\n      continue;\n"
        "    }\n    if (total > 10) {\n      break;\n    }\n    total += i;\n  }\n  return total;\n}\n",
        "function f(xs: number[], k: number): number {\n  let i = 0;\n  let total = 0;\n  while (i < k) {\n    i += 1;\n"
        "    if (i === 3) {\n      continue;\n    }\n    if (total > 10) {\n      break;\n    }\n    total += i;\n  }\n  return total;\n}\n"),
    "element loop, alias mutation, early return": (
        "def f(rows, target):\n    seen = []\n    for row in rows:\n        if row == target:\n            return seen\n"
        "        seen.append(row)\n    alias = seen\n    alias.append(target)\n    return alias\n",
        "function f(rows, target) {\n  const seen = [];\n  for (const row of rows) {\n    if (row === target) {\n      return seen;\n"
        "    }\n    seen.push(row);\n  }\n  const alias = seen;\n  alias.push(target);\n  return alias;\n}\n",
        "function f(rows: number[], target: number): number[] {\n  const seen: number[] = [];\n  for (const row of rows) {\n"
        "    if (row === target) {\n      return seen;\n    }\n    seen.push(row);\n  }\n  const alias = seen;\n  alias.push(target);\n"
        "  return alias;\n}\n"),
}


@pytest.mark.parametrize("case", sorted(CONFORMANCE))
def test_equivalent_functions_give_equal_observations_in_every_language(case):
    python, javascript, typescript = CONFORMANCE[case]
    results = [flow("m.py", python), flow("m.js", javascript), flow("m.ts", typescript)]
    for result in results:
        assert result["status"] == "available" and result["validation"] == {"status": "valid", "failed": []}
        assert result["version"] == 2 and result["ir_version"] == FLOW_IR_VERSION
        assert result["effects_status"] == "established", result["unknown_effects"]
    assert observations(results[0]) == observations(results[1]) == observations(results[2])


def test_short_circuit_operands_are_separate_tests_joined_by_edges():
    result = flow("m.py", CONFORMANCE["branches, short circuit, early return"][0])
    ids = {b["id"]: b["op_id"] for b in result["blocks"]}
    edges = {(ids[s], ids[t], label) for s, t, label in result["edges"]}
    # 'x and not y': y is tested only when x is true; 'not' swaps y's outcomes.
    assert ("op:1", "op:1.and1.not", "true") in edges
    assert ("op:1.and1.not", "op:1.body.0", "false") in edges
    assert ("op:1.and1.not", "op:1.else.0", "true") in edges
    # 'x or y': y is tested only when x is false.
    assert ("op:1.else.0", "op:1.else.0.or1", "false") in edges
    assert ("op:1.else.0", "op:1.else.0.body.0", "true") in edges


def test_operation_ids_are_stable_when_unrelated_source_moves():
    source = CONFORMANCE["while loop, continue, break"][0]
    moved = "import math\n\n\ndef other(a):\n    return a\n\n\n" + source
    before, after = flow("m.py", source, "f"), flow("m.py", moved, "f")
    assert observations(before) == observations(after)
    assert [b["line"] for b in before["blocks"][1:-1]] != [b["line"] for b in after["blocks"][1:-1]]
    assert [s["id"] for s in before["symbols"]] == [s["id"] for s in after["symbols"]]


def test_classic_counting_loop_runs_the_update_before_the_back_edge():
    result = flow("m.js", "function f(n) { let s = 0; for (let i = 0; i < n; i++) { if (i % 2) continue; s += i; } return s; }")
    ids = {b["id"]: b["op_id"] for b in result["blocks"]}
    edges = {(ids[s], ids[t], label) for s, t, label in result["edges"]}
    assert {("op:1.init", "op:1", "next"), ("op:1.body.0.body.0", "op:1.update", "continue"),
            ("op:1.update", "op:1", "back")} <= edges
    assert block(result, "op:1")["reaching"]["i"] == [block(result, "op:1.init")["id"], block(result, "op:1.update")["id"]]


@pytest.mark.parametrize("path,source,reason", [
    ("m.py", "def f(p):\n    v = 0\n    try:\n        v = int(p)\n    except ValueError:\n        return -1\n    return v\n", "Try statement"),
    ("m.py", "def f(p):\n    v = 0\n    with open(p) as fh:\n        v = fh.read()\n    return v\n", "With statement"),
    ("m.js", "function f(p) { let v = 0; switch (p) { case 1: v = 2; } return v; }", "SwitchStatement statement"),
    ("m.js", "function f(p) { let v = 0; do { v = v + 1; } while (v < p); return v; }", "DoStatement statement"),
])
def test_constructs_outside_the_ir_are_partial_with_conservative_facts(path, source, reason):
    result = flow(path, source)
    assert result["status"] == "partial"
    unsupported, = result["unsupported"]
    assert unsupported["reason"] == reason and unsupported["op_id"] == "op:1"
    unknown = block(result, "op:1")
    assert unknown["op"] == "unknown" and "v" in unknown["may_writes"]
    exit_id = result["blocks"][-1]["id"]
    assert [unknown["id"], exit_id, "unknown"] in [list(e) for e in result["edges"]]
    # The definition inside the unsupported statement may reach the return, and does not kill the earlier one.
    returned = next(b for b in result["blocks"] if b["op"] == "return" and "v" in b["reads"])
    assert set(returned["reaching"]["v"]) == {block(result, "op:0")["id"], unknown["id"]}
    assert result["effects_status"] == "unknown"


@pytest.mark.parametrize("document,problem", [
    ([{"op": "simple"}], "unsupported flow IR version"),
    ({"version": "samanvaya-flow-ir-v1", "language": "python", "status": "lowered", "statements": []},
     "unsupported flow IR version"),
    ({"version": FLOW_IR_VERSION, "language": "cobol", "status": "lowered", "statements": []}, "unsupported language"),
    ({"version": FLOW_IR_VERSION, "language": "python", "status": "lowered",
      "statements": [{"op": "goto", "line": 1, "end": 1}]}, "unknown operation"),
    ({"version": FLOW_IR_VERSION, "language": "python", "status": "lowered",
      "statements": [{"op": "simple", "line": 1, "end": 1, "reads": [3], "writes": [], "may_writes": [],
                      "assigns": [], "effects": []}]}, "malformed 'simple' operation"),
    ({"version": FLOW_IR_VERSION, "language": "python", "status": "lowered",
      "statements": [{"op": "branch", "line": 1, "end": 1, "reads": [], "writes": [], "may_writes": [],
                      "assigns": [], "effects": [], "body": [], "otherwise": []}]}, "malformed or oversized condition"),
    ({"version": FLOW_IR_VERSION, "language": "python", "status": "lowered",
      "statements": [{"op": "break", "line": 1, "end": 1, "reads": [], "writes": [], "may_writes": [], "assigns": [],
                      "effects": [], "body": [{"op": "simple", "line": 1, "end": 1, "reads": [], "writes": [],
                                               "may_writes": [], "assigns": [], "effects": []}]}]},
     "'break' cannot carry 'body'"),
    ({"version": FLOW_IR_VERSION, "language": "python", "status": "lowered",
      "statements": [{"op": "simple", "line": 1, "end": 1, "reads": [], "writes": [], "may_writes": [], "assigns": [],
                      "effects": [{"kind": "teleport"}]}]}, "malformed 'simple' operation"),
])
def test_malformed_ir_is_rejected_and_never_drawn(document, problem):
    assert validate_ir(document) == problem
    result = analyze(document, [])
    assert result["status"] == "unavailable" and result["reason"] == problem and "blocks" not in result


def test_the_ir_language_must_match_the_function():
    import ast
    document = python_statements(ast.parse("def f(x):\n    return x\n").body[0])
    assert validate_ir(document) is None
    assert analyze(document, ["x"], language="typescript")["status"] == "unavailable"


@pytest.mark.parametrize("corrupt,failure", [
    (lambda edges: [e for e in edges if e[2] != "false"], "a test has one true and one false successor"),
    (lambda edges: edges + [(1, 0, "next")], "nothing enters the entry"),
    (lambda edges: edges + [(1, 2, "sideways")], "edge labels are known"),
    (lambda edges: [e for e in edges if e[2] != "back"], "straight-line blocks have one successor"),
    (lambda edges: [(s, t, "back" if label == "return" else label) for s, t, label in edges],
     "return and raise go only to the exit"),
])
def test_graph_validation_detects_broken_edges(corrupt, failure):
    result = flow("m.py", "def f(xs):\n    out = []\n    for x in xs:\n        out.append(x)\n    return out\n")
    assert validate_graph(result["blocks"], result["edges"]) == []
    assert failure in validate_graph(result["blocks"], corrupt(copy.deepcopy(result["edges"])))


# --- SEM-03: data flow and alias effects -----------------------------------------------

def returned(result, name):
    target = next(b for b in result["blocks"] if b["op"] == "return" and name in b["reads"])
    return [result["blocks"][i]["op_id"] for i in target["reaching"][name]], target


@pytest.mark.parametrize("path,source,sites,uninitialized", [
    ("m.py", "def f(x, y):\n    v = x\n    v = y\n    return v\n", ["op:1"], []),                 # rebinding kills
    ("m.js", "function f(x, y) { let v = x; v = y; return v; }", ["op:1"], []),
    ("m.py", "def f(x, y):\n    v = x\n    if x:\n        v = y\n    return v\n", ["op:0", "op:1.body.0"], []),
    ("m.py", "def f(c):\n    if c:\n        v = 1\n    return v\n", ["op:0.body.0"], ["v"]),   # a path with no definition
    ("m.ts", "function f(c: boolean) { let v; if (c) { v = 1; } return v; }", ["op:0", "op:1.body.0"], []),
    # A definition inside a short-circuit operand may not run: it does not kill the earlier one.
    ("m.py", "def f(a):\n    v = 0\n    w = a and (v := 1)\n    return v\n", ["op:0", "op:1"], []),
    ("m.js", "function f(a) { let v = 0; const w = a && (v = 1); return v; }", ["op:0", "op:1"], []),
])
def test_reaching_definitions_follow_rebinding_merges_and_conditional_writes(path, source, sites, uninitialized):
    result = flow(path, source)
    found, target = returned(result, "v")
    assert sorted(found) == sorted(sites)
    assert target["uninitialized"] == uninitialized


@pytest.mark.parametrize("source,status,kind", [
    ("def f(xs):\n    return len(xs)\n", "established", "builtin"),
    ("def f(xs):\n    len = max\n    return len(xs)\n", "unknown", "local"),
    ("def len(v):\n    return 0\n\ndef f(xs):\n    return len(xs)\n", "unknown", "module"),
])
def test_a_shadowed_builtin_is_not_treated_as_the_builtin(source, status, kind):
    result = flow("m.py", source, "f")
    assert result["effects_status"] == status, result["unknown_effects"]
    assert {s["name"]: s["kind"] for s in result["symbols"]}["len"] == kind


@pytest.mark.parametrize("path,source,mutated", [
    ("m.py", "def f(xs):\n    b = xs\n    b.append(1)\n    return 0\n", ["xs"]),
    ("m.js", "function f(xs) { const b = xs; b.push(1); return 0; }", ["xs"]),
    ("m.py", "def f(xs):\n    c = [xs]\n    c[0].append(1)\n    return 0\n", ["xs"]),             # through a container
    ("m.py", "def f(grid: list[list[int]]):\n    for row in grid:\n        row.append(0)\n    return 0\n", ["grid"]),
    ("m.py", "def f(xs, k):\n    d = {}\n    d[k] = xs\n    d[k].append(1)\n    return 0\n", ["xs"]),
    ("m.js", "function f(xs) { const o = {}; o.items = xs; o.items.push(1); return 0; }", ["xs"]),
    ("m.py", "def f(xs: list[int]):\n    b = list(xs)\n    b.append(1)\n    return b\n", []),     # a copy breaks the alias
    ("m.py", "def f(xs: list[int]):\n    b = xs[:]\n    b.append(1)\n    return b\n", []),
    ("m.js", "function f(xs: number[]) { const b = xs.slice(); b.push(1); return b; }".replace("xs: number[]", "xs"), None),
])
def test_mutation_through_any_alias_is_attributed_to_the_original(path, source, mutated):
    result = flow(path, source)
    if mutated is None:   # untyped JS receiver: the slice has no established kind, so the push is unknown
        assert result["effects_status"] == "unknown"
        return
    assert result["parameters_mutated"] == mutated
    if not mutated:
        assert result["effects_status"] == "established", result["unknown_effects"]


def test_a_typed_slice_in_typescript_is_a_fresh_list():
    result = flow("m.ts", "function f(xs: number[]) { const b = xs.slice(); b.push(1); return b; }")
    assert result["parameters_mutated"] == [] and result["effects_status"] == "established"


@pytest.mark.parametrize("path,source,reason", [
    ("m.py", "def f(xs, g):\n    g(xs)\n    return xs\n", "call through local value 'g'"),
    ("m.py", "def f(xs):\n    xs.frobnicate()\n    return xs\n", "method 'frobnicate' on 'xs', whose kind is not established"),
    ("m.py", "import numpy\n\ndef f(xs):\n    numpy.sort(xs)\n    return xs\n", "'numpy.sort' has no documented effect"),
    ("m.py", "def f(xs: list[int], key):\n    xs.sort(key=key)\n    return xs\n", "callback 'key' may have any effect"),
    ("m.js", "class A { f(x) { this.items.push(x); return 0; } }", "method 'push' on 'this[...]', whose kind is not established"),
    ("m.js", "import {sortBy} from 'lodash';\nexport function f(xs) { sortBy(xs); return xs; }", "'lodash.sortBy' has no documented effect"),
])
def test_effects_without_a_contract_are_unknown_and_mutate_what_they_reach(path, source, reason):
    result = flow(path, source)
    assert result["effects_status"] == "unknown"
    assert reason in [u["reason"] for u in result["unknown_effects"]]
    assert result["parameters_mutated"]


@pytest.mark.parametrize("path,source,mutated", [
    ("m.py", "import heapq\n\ndef f(h: list[int], x: int):\n    heapq.heappush(h, x)\n    return 0\n", ["h"]),
    ("m.py", "from bisect import insort\n\ndef f(xs: list[int], x: int):\n    insort(xs, x)\n    return 0\n", ["xs"]),
    ("m.py", "def f(xs: list[int]):\n    return sorted(xs, key=len)\n", []),
    ("m.js", "function f(xs: number[]) { return Math.max(xs.length, 1); }", []),
])
def test_documented_library_contracts_are_applied(path, source, mutated):
    result = flow(path.replace(".js", ".ts"), source)
    assert result["effects_status"] == "established", result["unknown_effects"]
    assert result["parameters_mutated"] == mutated


def test_parameters_that_may_share_an_object_are_reported_separately():
    result = flow("m.py", "def f(xs: list[int], ys: list[int], n: int):\n    xs.append(n)\n    return 0\n")
    assert result["parameters_mutated"] == ["xs"]
    assert result["parameters_possibly_mutated_through_aliasing"] == ["ys"]   # n is an int: it cannot share
    assert block(result, "op:0")["mutates"] == ["xs"]


def test_a_mutation_reaches_only_names_that_can_see_the_object():
    result = flow("m.py", "def f(xs: list[int]):\n    a = []\n    b = a\n    c = []\n    b.append(1)\n    return c\n")
    assert block(result, "op:3")["mutates"] == ["a", "b"]
    assert result["parameters_mutated"] == []
