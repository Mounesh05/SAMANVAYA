"""Closure W1 / SEM-08, I-06: each cost model is stated where it is used, or no bound is claimed.

The probe set covers the SEM-08 inputs: input value versus cardinality, lazy
generators, allocation and recurrence, hash operations and growth. Every
expected bound is derived by hand. Expected-case hashing and amortized list
growth are listed as assumptions on the bound that relies on them; repeated
string concatenation, whose cost depends on element lengths and interpreter
reuse, is unknown rather than O(n).
"""

import ast
import textwrap

import pytest

from intelligence.algorithms.discovery import complexity


def estimate(source):
    node = ast.parse(textwrap.dedent(source)).body[0]
    return complexity.estimate(node, node.name, facts=(), parameter_annotations={})


def test_list_growth_states_the_amortized_model():
    record = estimate("def f(xs):\n    out = []\n    for x in xs:\n        out.append(x)\n    return out\n")
    assert (record["time_complexity"], record["space_complexity"]) == ("O(n)", "O(n)")
    assert complexity.APPEND_ASSUMPTION in record["assumptions"]


def test_a_keyed_store_states_the_hashing_model():
    record = estimate("def f(xs):\n    d = {}\n    for x in xs:\n        d[x] = 1\n    return d\n")
    assert (record["time_complexity"], record["space_complexity"]) == ("O(n)", "O(n)")
    assert complexity.HASHING_ASSUMPTION in record["assumptions"]
    assert complexity.APPEND_ASSUMPTION not in record["assumptions"]


def test_a_numeric_accumulator_needs_no_model():
    record = estimate("def f(xs):\n    t = 0\n    for x in xs:\n        t += x\n    return t\n")
    assert (record["time_complexity"], record["space_complexity"]) == ("O(n)", "O(1)")
    assert record["assumptions"] == []


@pytest.mark.parametrize("update", ["s += x", "s = s + x"])
def test_repeated_string_concatenation_claims_no_bound(update):
    record = estimate(f"def f(xs):\n    s = ''\n    for x in xs:\n        {update}\n    return s\n")
    assert record["time_complexity"] is None and record["space_complexity"] is None
    assert any(complexity.STRING_CONCATENATION in reason for reason in record["unknown_reasons"])


def test_one_concatenation_outside_a_loop_is_not_an_accumulator():
    record = estimate("def f(a, b):\n    s = ''\n    s += 'x'\n    return s\n")
    assert record["time_complexity"] == "O(1)"


def test_a_generator_consumed_in_place_is_linear_with_constant_space():
    record = estimate("def f(xs):\n    return sum(x * x for x in xs)\n")
    assert (record["time_complexity"], record["space_complexity"]) == ("O(n)", "O(1)")


def test_a_generator_stored_and_consumed_later_has_no_invented_time_bound():
    record = estimate("def f(xs):\n    g = (x * x for x in xs)\n    return list(g)\n")
    assert record["time_complexity"] is None and record["unknown_reasons"]


@pytest.mark.parametrize("source,time,space", [
    ("def f(n):\n    if n <= 0:\n        return 0\n    return f(n - 1) + 1\n", "O(n)", "O(n)"),
    ("def f(n):\n    if n <= 1:\n        return 0\n    return f(n // 2) + 1\n", "O(log n)", "O(log n)"),
    ("def f(n):\n    if n <= 1:\n        return n\n    return f(n - 1) + f(n - 2)\n", "O(1.619^n)", "O(n)"),
])
def test_recurrences_report_time_and_stack_depth_under_a_stated_input_model(source, time, space):
    record = estimate(source)
    assert (record["time_complexity"], record["space_complexity"]) == (time, space)
    assert any("Nonnegative integer input" in a for a in record["assumptions"])


def test_input_value_and_input_cardinality_are_different_dimensions():
    by_value = estimate("def f(n):\n    t = 0\n    for i in range(n):\n        t += i\n    return t\n")
    by_size = estimate("def f(xs):\n    t = 0\n    for x in xs:\n        t += x\n    return t\n")
    assert by_value["time_complexity"] == by_size["time_complexity"] == "O(n)"
    assert by_value["dimension_bindings"] == {"n": "n"} and by_size["dimension_bindings"] == {"n": "xs"}


def test_the_models_are_stated_in_every_report_limitation():
    limitations = " ".join(estimate("def f(xs):\n    return len(xs)\n")["limitations"])
    assert "expected constant cost of hashing" in limitations and "amortized" in limitations
    assert "string concatenation" in limitations
