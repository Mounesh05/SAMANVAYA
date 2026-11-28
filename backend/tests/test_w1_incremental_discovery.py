"""Closure W1 / SEM-07, I-11: bounded context keeps what matters, says what it covered,
and incremental reuse never changes a result or crosses a tenant.
"""

import asyncio

import pytest

from intelligence.algorithms.discovery import service
from intelligence.algorithms.discovery.service import analysis_order, clear_extraction_cache, discover_sources
from test_pr_algorithm_intelligence import workflow, run  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def empty_cache():
    clear_extraction_cache()
    yield
    clear_extraction_cache()


def discover(sources, **options):
    return asyncio.run(discover_sources(sources, "repo", "rev", **options))


def dump(report, *, without_cache_counter=True):
    data = report.model_dump(mode="json")
    if without_cache_counter:
        data["coverage"].pop("files_from_cache", None)
    return data


def functions(count, prefix):
    return "".join(f"def {prefix}{i}(x):\n    return x + {i}\n\n" for i in range(count))


def test_without_a_priority_the_order_is_alphabetical_and_coverage_is_complete():
    sources = {"b.py": "def b():\n    return 1\n", "a.py": "def a():\n    return 2\n"}
    assert analysis_order(sources) == ["a.py", "b.py"]
    coverage = discover(sources).coverage
    assert coverage["complete"] and coverage["files_analysed"] == 2 and coverage["order"] == "alphabetical"


def test_dependencies_and_dependents_come_before_tests_and_other_context():
    sources = {
        "app/zeta.py": "def handle(x):\n    return x\n",                 # the changed file
        "app/uses_zeta.py": "from app.zeta import handle\n",            # dependent
        "app/alpha.py": "def other():\n    return 0\n",                 # unrelated, alphabetically first
        "tests/test_misc.py": "def test_x():\n    assert True\n",       # unrelated test
        ".samanvaya/requirements.json": "{}",
    }
    assert analysis_order(sources, ["app/zeta.py"]) == [
        ".samanvaya/requirements.json", "app/zeta.py", "app/uses_zeta.py", "tests/test_misc.py", "app/alpha.py"]


def test_the_changed_file_survives_the_function_bound(monkeypatch):
    monkeypatch.setattr(service, "MAX_FUNCTIONS", 4)
    sources = {"a.py": functions(3, "a"), "b.py": functions(3, "b"), "z.py": "def changed(x):\n    return x * 2\n"}
    unprioritised = discover(sources)
    assert "changed" not in [f.name for f in unprioritised.functions]
    prioritised = discover(sources, priority=["z.py"])
    assert [f.name for f in prioritised.functions][0] == "changed"
    coverage = prioritised.coverage
    # z.py (1) + a.py (3) fill the bound; b.py is not reached and is reported as such.
    assert not coverage["complete"] and coverage["changed_files_analysed"] == 1
    assert coverage["files_skipped"] == {"analysis_bound": 1} and coverage["functions_dropped"] == 0
    assert coverage["changed_files_not_analysed"] == []
    # Unprioritised: a.py (3) + b0 retained, b1/b2 dropped, z.py never reached.
    assert unprioritised.coverage["functions_retained"] == 4 and unprioritised.coverage["functions_dropped"] == 2
    assert unprioritised.coverage["files_skipped"] == {"analysis_bound": 1}


def test_skipped_paths_do_not_consume_the_file_bound(monkeypatch):
    monkeypatch.setattr(service, "MAX_FILES", 2)
    sources = {"0.txt": "x", "1.md": "y", "a.py": "def a():\n    return 1\n", "b.py": "def b():\n    return 2\n"}
    report = discover(sources)
    assert {f.name for f in report.functions} == {"a", "b"}
    assert report.coverage["files_skipped"] == {"unsupported_or_unsafe_path": 2}


BASE = {
    "lib/helpers.py": "def scale(x):\n    return x * 2\n",
    "app/main.py": "from lib.helpers import scale\n\ndef run(xs):\n    return [scale(x) for x in xs]\n",
    "web/ui.js": "function total(xs) { let t = 0; for (const x of xs) { t += x; } return t; }",
}
# The head renames the helper: main.py is byte-identical, yet its call must re-resolve.
HEAD = {**BASE, "lib/helpers.py": "def double(x):\n    return x * 2\n"}


def test_a_cached_run_equals_a_clean_run():
    scope = ("org-a", "P1")
    clean_base, clean_head = discover(BASE), discover(HEAD, priority=["lib/helpers.py"])
    cached_base = discover(BASE, cache_scope=scope)
    cached_head = discover(HEAD, priority=["lib/helpers.py"], cache_scope=scope)
    assert dump(cached_base) == dump(clean_base)
    assert dump(cached_head) == dump(clean_head)
    assert cached_head.coverage["files_from_cache"] == 2  # main.py and ui.js reused, helpers.py re-extracted


def test_dependents_of_a_changed_file_are_re_linked():
    scope = ("org-a", "P1")
    discover(BASE, cache_scope=scope)
    head = discover(HEAD, priority=["lib/helpers.py"], cache_scope=scope)

    def call_from_run(report):
        run_function = next(f for f in report.functions if f.name == "run")
        return next(c for c in run_function.calls if c["target"] == "scale")

    base_call = call_from_run(discover(BASE))
    head_call = call_from_run(head)
    assert base_call.get("resolved_function_id")
    assert not head_call.get("resolved_function_id")  # scale no longer exists in the head


def test_reuse_is_scoped_to_one_tenant():
    discover(BASE, cache_scope=("org-a", "P1"))
    assert discover(BASE, cache_scope=("org-a", "P1")).coverage["files_from_cache"] == 3
    assert discover(BASE, cache_scope=("org-b", "P1")).coverage["files_from_cache"] == 0
    assert discover(BASE, cache_scope=("org-a", "P2")).coverage["files_from_cache"] == 0
    assert discover(BASE).coverage["files_from_cache"] == 0  # no scope, no reuse


@pytest.mark.parametrize("scope", [("",), ("org",) + (None,), "org-a", ["org-a"]])
def test_an_invalid_scope_is_rejected(scope):
    report = discover({"a.py": "def a():\n    return 1\n"}, cache_scope=scope)
    # The extraction error is reported per file; nothing is cached or guessed.
    assert report.functions == [] and report.coverage["files_skipped"] == {"extraction_unavailable": 1}


def test_a_change_to_the_extractor_code_invalidates_reuse(monkeypatch):
    discover(BASE, cache_scope=("org-a", "P1"))
    monkeypatch.setattr(service, "EXTRACTOR_FINGERPRINT", "different-extractor")
    assert discover(BASE, cache_scope=("org-a", "P1")).coverage["files_from_cache"] == 0


def test_cached_extractions_are_not_shared_mutable_state():
    scope = ("org-a", "P1")
    first = discover(BASE, cache_scope=scope)
    first.functions[0].structure["control_flow"] = {"tampered": True}
    second = discover(BASE, cache_scope=scope)
    assert dump(second) == dump(discover(BASE))


@pytest.mark.anyio
async def test_the_pr_flow_prioritises_changed_files_and_reports_coverage(workflow):  # noqa: F811
    result = await run(workflow)
    stored = await workflow.db.code_quality_runs.find_one({"run_id": result["run_id"] + "-head"})
    coverage = stored["function_discovery"]["coverage"]
    assert coverage["method"] == "discovery-coverage-v1"
    assert coverage["changed_files"] >= 1 and coverage["changed_files_analysed"] == coverage["changed_files"]
