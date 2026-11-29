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
    "def visit(q):\n z=[]\n for x in q:\n  for y in z: pass\n  z.append(x)\n return z",
    "def visit(q):\n z=[]\n for x in q:\n  z.append(x)\n  for y in z: pass\n return z",
])
def test_unproved_loop_or_recursion_cannot_receive_a_finite_time_bound(source):
    module = semantic.lower(source, "input.py", "python")
    result = semantic.analyze(module, "visit")
    assert result["time_complexity"] is None
    assert result["unknown_reasons"]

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
