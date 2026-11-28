"""Closure W1 / I-12: JavaScript and TypeScript are costed by the one shared engine.

Each case runs real discovery (the pinned TypeScript parser in
benchmark_worker/function_discovery.cjs), lowers the function into the shared
semantic IR and costs it with the same algebra as Python. Expected bounds are
derived by hand from the source and match the Python equivalents; constructs
outside the IR must abstain with a reason. No source is executed.
"""

import asyncio
import textwrap

import pytest

from domain.services.pr_algorithm_intelligence_service import static_findings
from intelligence.algorithms.discovery import complexity
from intelligence.algorithms.discovery.lowered import estimate_lowered
from intelligence.algorithms.discovery.service import discover_sources


def discovered(source, language="typescript", name=None):
    ext = {"typescript": "ts", "javascript": "js"}[language]
    report = asyncio.run(discover_sources({f"module.{ext}": textwrap.dedent(source)}, "fixture", "revision"))
    functions = [f for f in report.functions if name is None or f.name == name]
    assert functions, report.diagnostics
    return functions[0]


def cost(source, language="typescript", name=None):
    function = discovered(source, language, name)
    return estimate_lowered(function.structure.get("semantic_ir"), language)


PAIRS = [
    # (TypeScript, equivalent Python, expected time, expected space)
    ("function f(a: number[], b: number[]) { let s = 0; for (const x of a) { s += x; } for (const y of b) { s += y; } return s; }",
     "def f(a, b):\n    s = 0\n    for x in a:\n        s += x\n    for y in b:\n        s += y\n    return s\n", "O(n + m)", "O(1)"),
    ("function f(n: number) { let s = 0; for (let i = 0; i < n; i++) { for (let j = 0; j < i; j++) { s += 1; } } return s; }",
     "def f(n):\n    s = 0\n    for i in range(n):\n        for j in range(i):\n            s += 1\n    return s\n", "O(n²)", "O(1)"),
    ("function f(n: number) { let c = 0; while (n > 1) { n = Math.floor(n / 2); c += 1; } return c; }",
     "def f(n):\n    c = 0\n    while n > 1:\n        n = n // 2\n        c += 1\n    return c\n", "O(log n)", "O(1)"),
    ("function f(xs: number[], t: number) { let lo = 0; let hi = xs.length - 1; while (lo <= hi) { const mid = (lo + hi) >> 1;"
     " if (xs[mid] === t) return mid; if (xs[mid] < t) lo = mid + 1; else hi = mid - 1; } return -1; }",
     "def f(xs, t):\n    lo = 0\n    hi = len(xs) - 1\n    while lo <= hi:\n        mid = (lo + hi) >> 1\n        if xs[mid] == t:\n"
     "            return mid\n        if xs[mid] < t:\n            lo = mid + 1\n        else:\n            hi = mid - 1\n    return -1\n",
     "O(log n)", "O(1)"),
    ("function fib(n: number): number { if (n <= 1) return n; return fib(n - 1) + fib(n - 2); }",
     "def fib(n):\n    if n <= 1:\n        return n\n    return fib(n - 1) + fib(n - 2)\n", "O(1.619^n)", "O(n)"),
    ("function f(xs: number[]) { return xs.slice(); }", "def f(xs):\n    return xs[:]\n", "O(n)", "O(n)"),
]


@pytest.mark.parametrize("ts_source,py_source,time,space", PAIRS)
def test_typescript_and_python_equivalents_get_the_same_bound(ts_source, py_source, time, space):
    name = "fib" if "fib" in ts_source else "f"
    shared = cost(ts_source, name=name)
    assert (shared["time_complexity"], shared["space_complexity"]) == (time, space)
    import ast
    node = ast.parse(py_source).body[0]
    python = complexity.estimate(node, name, facts=(), parameter_annotations={})
    assert (python["time_complexity"], python["space_complexity"]) == (time, space)
    assert shared["semantic_ir"]["status"] == "lowered" and shared["language"] == "typescript"


def test_javascript_uses_the_same_engine():
    record = cost("function f(xs, ys) { let s = 0; for (const x of xs) { for (const y of ys) { s += 1; } } return s; }",
                  language="javascript")
    assert record["time_complexity"] == "O(n·m)" and record["method"] == complexity.METHOD


def test_element_magnitude_is_not_confused_with_length():
    # Counterexample REC-01.
    record = cost("function f(xs:number[]){let s=0;for(const x of xs){for(let j=0;j<x;j++){s+=j;}}return s;}")
    assert record["time_complexity"] == "O(n·m)"
    assert record["dimension_bindings"]["m"].endswith("maximum element magnitude")


def test_repeated_sorting_with_a_constant_comparator():
    record = cost("function f(tasks: number[]) { const remaining = [...tasks]; const out: number[] = [];"
                  " while (remaining.length) { remaining.sort((a, b) => a - b); out.push(remaining.shift()!); } return out; }")
    assert record["time_complexity"] == "O(n² log n)"


@pytest.mark.parametrize("source,reason", [
    # Counterexample REC-03A: the bound changes every iteration (JavaScript re-reads it).
    ("function f(n:number){let s=0;for(let i=0;i<n;i++){n+=1;s+=i;}return s;}", "bound is written"),
    # Counterexample REC-03B: strings need a length/allocation model.
    ('function f(xs){let s="";for(const x of xs){s+=x;}return s;}', "String values"),
    ("function f(xs: number[]) { return xs.sort((a, b) => expensive(a) - expensive(b)); }", "comparator"),
    ("function f(xs: number[]) { return xs.map(x => x * 2); }", "Method 'map'"),
    ("async function f(xs: number[]) { for (const x of xs) { await x; } }", "Async"),
    ("function f(o: {a: number}) { const {a} = o; return a; }", "Destructuring"),
])
def test_constructs_outside_the_ir_abstain_with_a_reason(source, reason):
    record = cost(source)
    assert record["status"] == "unknown" and record["time_complexity"] is None
    assert reason in record["unknown_reasons"][0]
    assert record["semantic_ir"]["status"] == "unsupported"


def test_reported_lines_refer_to_the_original_source():
    record = cost("""
        function f(n: number) {
          let c = 0;
          while (n > 1) {
            n = n >> 1;
            c += 1;
          }
          return c;
        }
        """)
    assert record["time_complexity"] == "O(log n)"
    assert any("Line 5" in note or "line 5" in note for note in record["derivation"]), record["derivation"]


def test_malformed_or_foreign_ir_never_produces_a_bound():
    assert estimate_lowered(None, "typescript")["time_complexity"] is None
    assert estimate_lowered({"version": "other", "status": "lowered"}, "typescript")["status"] == "unknown"
    forged = {"version": "samanvaya-ir-lowering-v1", "status": "lowered", "function": "f",
              "source": "import os\ndef f(n):\n    return n\n", "line_map": []}
    assert estimate_lowered(forged, "typescript")["status"] == "unknown"  # extra top-level code is rejected


def test_the_report_path_uses_the_shared_engine_for_typescript():
    function = discovered("function f(n: number) { let c = 0; while (n > 1) { n = Math.floor(n / 2); c += 1; } return c; }")
    record = static_findings({**function.model_dump(), "language": "typescript"},
                             "function f(n: number) { let c = 0; while (n > 1) { n = Math.floor(n / 2); c += 1; } return c; }")
    assert record["complexity"]["time_complexity"] == "O(log n)"
    assert record["complexity"]["semantic_ir"]["status"] == "lowered"
    assert "legacy_estimator" not in record["complexity"]


def test_historical_discovery_without_ir_keeps_the_labelled_legacy_estimate():
    legacy = {"name": "f", "language": "typescript", "structure": {"static_cost": {
        "method": "static-ts-ast-cost-v1", "status": "estimated", "time_complexity": "O(n)", "space_complexity": "O(1)"}}}
    record = static_findings(legacy, "function f(xs) {}")
    assert record["complexity"]["legacy_estimator"] is True
    assert record["complexity"]["time_complexity"] == "O(n)"


INDEX_BFS = ("function bfs(graph: Map<number, number[]>, start: number) { const seen = new Set([start]); const q = [start];"
             " let head = 0; while (head < q.length) { const v = q[head++]; for (const w of graph.get(v)!) {"
             " if (!seen.has(w)) { seen.add(w); q.push(w); } } } return seen; }")


def test_an_index_head_worklist_with_a_visited_guard_is_bounded_by_the_graph():
    record = cost(INDEX_BFS, name="bfs")
    assert (record["time_complexity"], record["space_complexity"]) == ("O(V + E)", "O(V)")


@pytest.mark.parametrize("old,new", [
    ("if (!seen.has(w)) { seen.add(w); q.push(w); }", "q.push(w);"),                 # no visited guard
    ("seen.add(w); q.push(w);", "q.push(w);"),                                       # guard never records
    ("const v = q[head++];", "const v = q[head]; head += 2;"),                       # skips entries
    ("let head = 0;", "let head = 1;"),                                              # wrong start
])
def test_index_head_worklists_without_the_full_argument_abstain(old, new):
    record = cost(INDEX_BFS.replace(old, new, 1), name="bfs")
    assert record["time_complexity"] != "O(V + E)"
