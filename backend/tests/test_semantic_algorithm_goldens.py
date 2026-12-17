"""Source-only golden cases from the definitive Phase 2 mathematical specification."""

from pathlib import Path

import pytest

from intelligence.algorithms import semantic


FIXTURES = Path(__file__).parent / "fixtures" / "semantic_goldens"
# Bounds assume unit-cost scalars. Hash and implementation-dependent operations
# also require explicit case/assumption labels below.
ORACLES = [
    ("rectangle_area", "O(1)", "O(1)"),
    ("combined_total", "O(n + m)", "O(1)"),
    ("pair_products", "O(n\u00b7m)", "O(1)"),
    ("count_ordered_pairs", "O(n\u00b2)", "O(1)"),
    ("halvings", "O(log n)", "O(1)"),
    ("locate", "O(log n)", "O(1)"),
    ("drain_largest", "O(n\u00b2 log n)", "O(n)"),
    ("growth", "O(\u03c6^n)", "O(n)"),
    ("bit_length", "O(log n)", "O(log n)"),
    ("sort_all", "O(n log n)", "O(n)"),
    ("reachable", "O(n + m)", "O(n)"),
    ("transform_each", "callback", None),
    ("ordered", "O(1)", "O(1)"),
    ("count_present", "O(n\u00b2)", "O(1)"),
    ("collatz_steps", None, "O(1)"),
    ("stuck", None, "O(1)"),
    ("duplicate", "O(n)", "O(1)"),
    ("ways", "O(n)", "O(n)"),
]


@pytest.mark.parametrize("language,extension", [("python", "py"), ("javascript", "js"), ("typescript", "ts")])
@pytest.mark.parametrize("case", range(1, 19), ids=lambda n: f"G-{n:02d}")
def test_semantic_golden(case, language, extension):
    path = FIXTURES / language / f"G-{case:02d}.{extension}"
    target, time, space = ORACLES[case - 1]
    module = semantic.lower(path.read_text(encoding="utf-8"), path.name, language)
    record = semantic.analyze(module, target if language == "python" else "subject")
    if case == 12:
        callback = "transform" if language == "python" else "callback"
        time = f"O(n\u00b7T_{callback})"
        assert record["status"] == record["space_status"] == "conditional"
        assert record["confidence"] == "low"
    else:
        assert record["space_complexity"] == space
    assert record["time_complexity"] == time
    if time is None:
        assert record["time_bound"] is None
        assert record["unknown_reasons"]
    if case == 4:
        assert record["time_bound"] == "tight"
    if case == 7:
        assert record["space_status"] == "conditional"
    if case in (11, 18):
        assert "expected" in record["cases"]
    if case == 17:
        assert record["output_space"] == "O(n)"


def test_cached_discovery_cost_cannot_be_applied_to_different_source():
    import asyncio

    from domain.services.pr_algorithm_intelligence_service import static_findings
    from intelligence.algorithms.discovery.service import discover_sources

    source = "def cost(xs):\n    for x in xs: pass\n"
    snapshot = asyncio.run(discover_sources({"work.py": source}, "repository"))
    function = snapshot.functions[0].model_dump()
    record = static_findings(function, source)["complexity"]
    assert record["method"] == "samanvaya-semantic-cost/1"
    assert record["time_complexity"] == "O(n)"
    assert static_findings(function, source + "# changed")["complexity"]["status"] == "unknown"


@pytest.mark.parametrize("source", [
    "def visit(x):\n if x > 1: return 0\n return visit(x-1)",
    "def visit(x):\n if x <= 1: return visit(x-1)\n return visit(x-2)",
    "def visit(q):\n z=[]\n for x in q:\n  z=z+[x]\n return z",
    # Doubling growth (extend by itself) is not one element per iteration: no finite bound.
    "def visit(q):\n z=[1]\n for x in q:\n  z.extend(z)\n  for y in z: pass\n return z",
])
def test_unproved_loop_or_recursion_cannot_receive_a_finite_time_bound(source):
    module = semantic.lower(source, "input.py", "python")
    result = semantic.analyze(module, "visit")
    assert result["time_complexity"] is None
    assert result["unknown_reasons"]


@pytest.mark.parametrize("source", [
    "def visit(q):\n z=[]\n for x in q:\n  for y in z: pass\n  z.append(x)\n return z",
    "def visit(q):\n z=[]\n for x in q:\n  z.append(x)\n  for y in z: pass\n return z",
])
def test_one_element_growth_per_iteration_bounds_the_inner_scan(source):
    # z holds at most |q| + 1 elements in any iteration, so the inner scan is O(n) and the total O(n²) (upper).
    result = semantic.analyze(semantic.lower(source, "input.py", "python"), "visit")
    assert (result["time_complexity"], result["time_bound"]) == ("O(n²)", "upper")

@pytest.mark.parametrize("language,path,source", [
    ("python", "input.py", "def visit():\n a=[1]\n b=a\n for x in a: b.append(x)\n return a"),
    ("python", "input.py", "def visit():\n a=[1]\n for x in a:\n  b=a\n  b.append(x)\n return a"),
    ("python", "input.py", "def visit(flag):\n a=[1]\n b=[]\n if flag: b=a\n for x in a: b.append(x)\n return a"),
    ("javascript", "input.js", "function visit(){const a=[1]; const b=a; for(const x of a) b.push(x); return a;}"),
    ("typescript", "input.ts", "function visit(){const a:number[]=[1]; for(const x of a){const b=a; b.push(x);} return a;}"),
])
def test_mutation_through_an_alias_invalidates_iteration_bound(language, path, source):
    result = semantic.analyze(semantic.lower(source, path, language), "visit")
    assert result["time_complexity"] is None
    assert result["space_complexity"] is None and result["output_space"] is None
    assert any("changes size while it is iterated" in reason for reason in result["unknown_reasons"])


@pytest.mark.parametrize("first,second,expected", [("n", "1", "O(n)"), ("1", "n", "O(n)"),
                                                   ("n", "m", "O(n + m)"), ("m", "n", "O(n + m)")])
def test_branch_magnitudes_are_joined(first, second, expected):
    source = f"""def visit(n: int, m: int, flag: bool):
    if flag:
        k = {first}
    else:
        k = {second}
    for i in range(k):
        pass
"""
    result = semantic.analyze(semantic.lower(source, "input.py", "python"), "visit")
    assert result["time_complexity"] == expected


@pytest.mark.parametrize("language,path,source", [
    ("python", "input.py", "def visit():\n a=[1]\n box=[a]\n for x in a: box[0].append(x)\n return a"),
    ("python", "input.py", "def grow(a: list): a.append(1)\ndef visit():\n a=[1]\n for x in a: grow(a)\n return a"),
    ("javascript", "input.js", "function visit(){const a=[1], box=[a]; for(const x of a) box[0].push(x); return a;}"),
    ("typescript", "input.ts", "function grow(a:number[]){a.push(1)} function visit(){const a=[1]; for(const x of a) grow(a); return a;}"),
    ("python", "input.py", "def grow(a): a.pop()\ndef relay(x): grow(x)\ndef visit():\n a=[1]\n for x in a: relay(a)"),
    ("javascript", "input.js", "function visit(i){const a=[1], box=[[], a]; for(const x of a) box[i].push(x);}"),
    ("python", "input.py", "def visit():\n a=[1]\n box=[[]]\n box[0]=a\n for x in a: box[0].append(x)"),
])
def test_indirect_iteration_mutation_invalidates_bounds(language, path, source):
    result = semantic.analyze(semantic.lower(source, path, language), "visit")
    assert result["time_complexity"] is None
    assert result["space_complexity"] is None and result["output_space"] is None
    assert any("changes size while it is iterated" in reason for reason in result["unknown_reasons"])


@pytest.mark.parametrize("language,source", [
    ("javascript", "function visit(n,m,f){let k; if(f){k=n;}else{k=m;} for(let i=0;i<k;i++){}}"),
    ("typescript", "function visit(n:number,m:number,f:boolean){let k=f?n:m; for(let i=0;i<k;i++){}}"),
])
def test_js_scalar_control_flow_keeps_both_dimensions(language, source):
    result = semantic.analyze(semantic.lower(source, "input.ts", language), "visit")
    assert result["time_complexity"] == "O(n + m)"


def test_resolved_call_mutating_separate_collection_does_not_block_iteration():
    source = "def grow(a): a.append(1)\ndef visit():\n a=[1]\n b=[]\n for x in a: grow(b)"
    result = semantic.analyze(semantic.lower(source, "input.py", "python"), "visit")
    assert result["time_complexity"] == "O(1)"


@pytest.mark.parametrize("language,source", [
    ("python", "def visit(callback):\n a=[1]\n box=[a]\n for x in a: callback(box)\n return a"),
    ("javascript", "function visit(callback){const a=[1];for(const x of a) callback(a);return a;}"),
    ("typescript", "function visit(){const a=[1];for(const x of a) unknown(a);return a;}"),
])
def test_unresolved_call_cannot_be_assumed_read_only_for_iteration_alias(language, source):
    result = semantic.analyze(semantic.lower(source, "input.ts", language), "visit")
    assert result["time_complexity"] is None
    assert result["space_complexity"] is None and result["output_space"] is None
    assert any("unresolved call may change" in reason for reason in result["unknown_reasons"])


@pytest.mark.parametrize("drain,expected_power", [
    ("ordered.append(heapq.heappop(remaining))", 1),
    ("remaining.sort()\n        ordered.append(remaining.pop(0))", 2),
])
@pytest.mark.parametrize("independent_scan", [False, True])
def test_historical_scheduler_bounds_only_contain_executed_dimensions(drain, expected_power, independent_scan):
    # Copying/heapifying m elements is dominated by heap draining. Repeated sorting
    # sums the per-iteration upper bound k log k over k=m..1. An independent scan
    # has no dominance relation with either operation over the second collection.
    source = f"""import heapq
def schedule(extra: list, tasks: list):
    {"for item in extra: pass" if independent_scan else "pass"}
    remaining = list(tasks)
    {"heapq.heapify(remaining)" if expected_power == 1 else "pass"}
    ordered = []
    while remaining:
        {drain}
    return ordered
"""
    record = semantic.analyze(semantic.lower(source, "input.py", "python"), "schedule")
    terms = {tuple((label, poly, log) for label, base, poly, log in term)
             for term in record["canonical"]["time"]}
    expected = {(("number of elements in parameter 'tasks'", expected_power, 1),)}
    if independent_scan:
        expected.add((("number of elements in parameter 'extra'", 1, 0),))
    assert terms == expected


@pytest.mark.parametrize("first,second,preamble,expected", [
    ("lo, mid", "mid, hi", "", "O(log n)"),
    ("lo, mid - 1", "mid + 1, hi", "", "O(log n)"),
    ("mid, hi + 1", "mid, hi", "", None),
    ("mid - 1, hi", "mid, hi", "", None),
    ("mid, hi", "lo, hi", "", None),
    ("mid, hi", "lo, mid", "    lo = lo - 2\n", None),
])
def test_recursive_interval_proves_progress_on_each_branch(first, second, preamble, expected):
    source = f"""def visit(lo: int, hi: int, flag: bool):
    if hi - lo <= 1:
        return 0
{preamble}    mid = (lo + hi) // 2
    if flag:
        return visit({first}, flag)
    return visit({second}, flag)
"""
    record = semantic.analyze(semantic.lower(source, "input.py", "python"), "visit")
    assert record["time_complexity"] == expected
    if expected is None:
        assert record["space_complexity"] is None and record["unknown_reasons"]
    else:
        assert record["space_complexity"] == "O(log n)"
        assert any("interval width" in detail["description"] for detail in record["dimension_details"])


@pytest.mark.parametrize("language,path", [("javascript", "input.js"), ("typescript", "input.ts")])
@pytest.mark.parametrize("next_hi,expected", [("mid - 1", "O(log n)"), ("hi + 1", None)])
def test_recursive_interval_progress_uses_the_shared_language_engine(language, path, next_hi, expected):
    args = "lo: number, hi: number, flag: boolean" if language == "typescript" else "lo, hi, flag"
    annotation = ": number" if language == "typescript" else ""
    source = f"""function visit({args}){annotation} {{
        if (hi - lo <= 1) return 0;
        const mid = Math.floor((lo + hi) / 2);
        if (flag) return visit(lo, {next_hi}, flag);
        return visit(mid + 1, hi, flag);
    }}"""
    record = semantic.analyze(semantic.lower(source, path, language), "visit")
    assert record["time_complexity"] == expected
    assert record["space_complexity"] == expected
