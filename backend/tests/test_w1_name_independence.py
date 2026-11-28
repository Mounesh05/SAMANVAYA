"""Closure W1 / SEM-01, I-01: no named-algorithm catalogue; names never change the analysis.

The legacy structural rules are frozen at their baseline set and only annotate;
production code holds no algorithm-name identifiers; and a deceptively named
function is analysed exactly like the same body under a neutral name. The
corpus-wide renaming check is docs/reports/application-closure/evidence/w1_names.
"""

import asyncio
import io
import pathlib
import re
import tokenize

import pytest

from domain.services.pr_algorithm_intelligence_service import static_findings
from intelligence.algorithms.discovery.control_flow import observations
from intelligence.algorithms.discovery.rules import PATTERN_RULES
from intelligence.algorithms.discovery.service import discover_sources

BACKEND = pathlib.Path(__file__).resolve().parents[1]
ALGORITHM_NAMES = re.compile(
    r"(?i)^(?:.*_)?(bfs|dfs|dijkstra|bellman_?ford|floyd|kruskal|prim|topo(?:logical)?_?sort|quick_?sort|merge_?sort"
    r"|heap_?sort|bubble_?sort|insertion_?sort|selection_?sort|binary_?search|knapsack|fibonacci|fib|lcs|edit_?distance"
    r"|levenshtein|two_?sum|sliding_?window|union_?find|kadane|a_?star)(?:_.*)?$")

BASELINE_RULES = {
    "fifo_graph_traversal", "lifo_graph_exploration", "visited_set_tracking", "recursion",
    "recursive_graph_exploration", "priority_queue_operations", "sorting_operations", "collection_filtering",
    "collection_search", "collection_accumulation", "memoized_recursion", "state_sentinel_marking",
}


def test_no_rule_was_added_to_the_frozen_structural_registry():
    assert set(PATTERN_RULES) == BASELINE_RULES


def production_python():
    for path in sorted(BACKEND.rglob("*.py")):
        relative = path.relative_to(BACKEND).as_posix()
        if relative.startswith(("tests/", "venv/", ".venv/")) or "/node_modules/" in relative:
            continue
        yield relative, path.read_text(encoding="utf-8", errors="replace")


def test_production_code_has_no_algorithm_name_identifiers():
    found, scanned = [], 0
    for relative, source in production_python():
        scanned += relative.startswith("intelligence/algorithms/")
        try:
            tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
        except (tokenize.TokenError, IndentationError, SyntaxError):
            continue
        found += [f"{relative}:{t.start[0]} {t.string}" for t in tokens
                  if t.type == tokenize.NAME and ALGORITHM_NAMES.match(t.string)]
    assert scanned >= 10, "the scan must cover the algorithm intelligence package"
    assert ALGORITHM_NAMES.match("dijkstra") and ALGORITHM_NAMES.match("run_bfs") and not ALGORITHM_NAMES.match("buffer")
    assert found == []


def test_the_js_workers_have_no_algorithm_name_identifiers():
    found = []
    for path in sorted((BACKEND / "benchmark_worker").glob("*.cjs")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("//", 1)[0]
            found += [f"{path.name}:{number} {name}" for name in re.findall(r"[A-Za-z_$][\w$]*", code)
                      if ALGORITHM_NAMES.match(name)]
    assert found == []


def analysis(path, source):
    report = asyncio.run(discover_sources({path: source}, "fixture", "revision"))
    language = {"py": "python", "js": "javascript", "ts": "typescript"}[path.rsplit(".", 1)[1]]
    result = {}
    for function in report.functions:
        record = function.model_dump()
        complexity = static_findings({**record, "language": language}, source)["complexity"]
        flow = record["structure"].get("control_flow") or {}
        result[function.line] = (complexity["time_complexity"], complexity["space_complexity"], complexity["status"],
                                 sorted(p["kind"] for p in record["detected_patterns"]),
                                 sorted(h["kind"] for h in record["task_hypotheses"]),
                                 flow.get("status"), flow.get("effects_status"),
                                 [b["op"] for b in flow.get("blocks", [])], len(observations(flow)["edges"]))
    return result


# Each pair: the same body under a deceptive algorithm name and under a neutral one.
PAIRS = [
    ("m.py", "def bubble_sort(items):\n    total = 0\n    for x in items:\n        total += x\n    return total\n",
     "def add_all(values):\n    acc = 0\n    for v in values:\n        acc += v\n    return acc\n"),
    ("m.py", "def binary_search(arr, target):\n    hits = 0\n    for a in arr:\n        for b in arr:\n"
             "            if a + b == target:\n                hits += 1\n    return hits\n",
     "def pairs(xs, t):\n    c = 0\n    for p in xs:\n        for q in xs:\n            if p + q == t:\n"
     "                c += 1\n    return c\n"),
    ("m.py", "def dijkstra(graph, start):\n    visited = []\n    for node in graph:\n        if node not in visited:\n"
             "            visited.append(node)\n    return visited\n",
     "def unique(xs, s):\n    out = []\n    for x in xs:\n        if x not in out:\n            out.append(x)\n    return out\n"),
    ("m.py", "def memoized_fib(n):\n    heap = []\n    for i in range(n):\n        heap.append(i)\n    return heap\n",
     "def build(k):\n    items = []\n    for j in range(k):\n        items.append(j)\n    return items\n"),
    ("m.js", "function quickSort(xs) { let s = 0; for (const x of xs) { s += x; } return s; }",
     "function total(vs) { let a = 0; for (const v of vs) { a += v; } return a; }"),
    ("m.ts", "function topoSort(edges: number[], n: number) { let c = 0; for (let i = 0; i < n; i++) { for (let j = 0; j < n; j++) { c += 1; } } return c; }",
     "function grid(xs: number[], k: number) { let t = 0; for (let p = 0; p < k; p++) { for (let q = 0; q < k; q++) { t += 1; } } return t; }"),
]


@pytest.mark.parametrize("path,deceptive,neutral", PAIRS)
def test_a_deceptive_name_is_analysed_like_the_same_body_under_a_neutral_name(path, deceptive, neutral):
    assert analysis(path, deceptive) == analysis(path, neutral)


def test_a_list_named_visited_is_still_costed_as_a_list():
    # The deceptive 'visited' name does not make membership O(1): the list scan is quadratic.
    time, space, *_ = analysis("m.py", PAIRS[2][1])[1]
    assert (time, space) == ("O(n²)", "O(n)")
