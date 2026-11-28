"""Closure W1 / I-06: one stated hashing model for every hash-based operation.

Before this, ``x in s`` was costed at the container size even when ``s`` was a set,
while ``d.get(k)`` on the same kind of container was O(1). The rule now is
(D-W1-10): every operation on a value established as a set or dict (membership,
get/setdefault, keyed access, add, discard, remove, keyed pop) takes the expected
constant cost of hashing, and the bound lists that assumption. Membership on a
sequence or on a value whose type is not established stays a scan bounded by its
size. Expected bounds are derived by hand.
"""

import ast
import asyncio
import textwrap

import pytest

from domain.services.pr_algorithm_intelligence_service import static_findings
from intelligence.algorithms.discovery import complexity
from intelligence.algorithms.discovery.service import discover_sources

HASHING = complexity.HASHING_ASSUMPTION


def estimate(source, annotations=None):
    node = ast.parse(textwrap.dedent(source)).body[0]
    return complexity.estimate(node, node.name, facts=(), parameter_annotations=annotations or {})


def lowered(path, source):
    report = asyncio.run(discover_sources({path: source}, "fixture", "revision"))
    language = "typescript" if path.endswith(".ts") else "javascript"
    record = report.functions[0].model_dump()
    return static_findings({**record, "language": language}, source)["complexity"]


LOOP = "def f(xs, ys):\n    {setup}\n    c = 0\n    for y in ys:\n        if {test}:\n            c += 1\n    return c\n"


@pytest.mark.parametrize("setup,test,time", [
    ("s = set(xs)", "y in s", "O(n + m)"),             # build the set (n), then m expected-O(1) tests
    ("s = {x: 1 for x in xs}", "y in s", "O(n + m)"),  # dict membership: the same rule
    ("s = {x: 1 for x in xs}", "s.get(y)", "O(n + m)"),  # get agrees with `in`
    ("s = {x: 1 for x in xs}", "y in s.keys()", "O(n + m)"),  # a keys view hashes too
    ("s = list(xs)", "y in s", "O(m·n)"),              # a list is scanned on every test
])
def test_membership_follows_one_rule_for_every_hashed_container(setup, test, time):
    record = estimate(LOOP.format(setup=setup, test=test))
    assert record["time_complexity"] == time
    hashed = not setup.startswith("s = list")
    assert (HASHING in record["assumptions"]) is hashed


def test_membership_on_a_value_of_unestablished_type_is_a_scan():
    # An unannotated parameter may be a list: no hashing is assumed.
    record = estimate("def f(xs, ys):\n    c = 0\n    for y in ys:\n        if y in xs:\n            c += 1\n    return c\n")
    assert record["time_complexity"] in ("O(m·n)", "O(n·m)")
    assert HASHING not in record["assumptions"]


def test_an_annotated_set_parameter_uses_the_hashing_model():
    record = estimate("def f(xs, ys):\n    c = 0\n    for y in ys:\n        if y in xs:\n            c += 1\n    return c\n",
                      {"xs": "set[int]"})
    # Only ys contributes a dimension, so it takes the first letter.
    assert (record["time_complexity"], record["dimension_bindings"]) == ("O(n)", {"n": "ys"})
    assert HASHING in record["assumptions"]


@pytest.mark.parametrize("operation,time", [
    ("s.remove(y)", "O(n + m)"),    # set.remove hashes; list.remove would scan
    ("s.discard(y)", "O(n + m)"),   # previously an undocumented (unknown) operation
    ("s.add(y)", "O(n + m)"),
])
def test_set_updates_use_the_hashing_model(operation, time):
    source = f"def f(xs, ys):\n    s = set(xs)\n    for y in ys:\n        {operation}\n    return s\n"
    record = estimate(source)
    assert record["time_complexity"] == time
    assert HASHING in record["assumptions"]


def test_list_remove_and_keyed_dict_pop_differ_by_container_kind():
    list_remove = estimate("def f(xs, ys):\n    s = list(xs)\n    for y in ys:\n        s.remove(y)\n    return s\n")
    dict_pop = estimate("def f(xs, ys):\n    s = {x: 1 for x in xs}\n    for y in ys:\n        s.pop(y)\n    return s\n")
    assert list_remove["time_complexity"] in ("O(m·n)", "O(n·m)")
    assert dict_pop["time_complexity"] == "O(n + m)"
    assert HASHING in dict_pop["assumptions"] and HASHING not in list_remove["assumptions"]


def test_the_rule_is_stated_in_every_report_limitation():
    record = estimate("def f(xs):\n    return len(xs)\n")
    assert any("expected constant cost of hashing" in item for item in record["limitations"])


@pytest.mark.parametrize("path,source,time,hashed", [
    ("m.js", "function f(xs, ys) { const s = new Set(xs); let c = 0; for (const y of ys) { if (s.has(y)) { c += 1; } } return c; }",
     "O(n + m)", True),
    ("m.js", "function f(xs, ys) { let c = 0; for (const y of ys) { if (xs.includes(y)) { c += 1; } } return c; }",
     "O(m·n)", False),
    ("m.ts", "function f(xs: number[], ys: number[]) { const s = new Set(xs); let c = 0; for (const y of ys) { if (s.has(y)) { c += 1; } } return c; }",
     "O(n + m)", True),
])
def test_javascript_and_typescript_follow_the_same_rule(path, source, time, hashed):
    record = lowered(path, source)
    assert record["time_complexity"] in (time, time.replace("m·n", "n·m"))
    assert (HASHING in record["assumptions"]) is hashed
