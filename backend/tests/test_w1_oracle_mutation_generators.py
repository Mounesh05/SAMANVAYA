"""Closure W1 / AL-17, AL2-CORE-07, AL2-CORE-08: the oracle, forbidden mutation and generators.

* The approved expected value is the oracle: two implementations agreeing on the
  same wrong answer are both rejected; agreement is never correctness.
* With ``mutation: forbidden`` a candidate that changes its input fails, however
  fast, and cannot win.
* The seeded input generator is reproducible and identical in Python and Node.

Only the fixed worker checks run here; no candidate source is executed.
"""

import pytest

from benchmark_worker import python_worker
from test_deterministic_decision import case, decide, fixture
from test_function_workers import node_checks, node_data

CONTRACT = {"correctness": "expected", "output_schema": {}, "mutation": "allowed", "output": {"source": "return"}}
DATASET = {"args": [[1, 2]], "expected": 3}


def python_accepts(output, args, dataset, contract):
    try:
        python_worker.check_function_result(output, args, dataset, contract)
        return True
    except ValueError:
        return False


def test_two_implementations_agreeing_on_a_wrong_answer_are_both_rejected():
    outputs = {"current": 4, "previous": 4}  # identical, and both differ from the approved expected value
    actions = [{"kind": "result", "output": o, "args": [[1, 2]], "dataset": DATASET, "contract": CONTRACT}
               for o in outputs.values()]
    assert [python_accepts(o, [[1, 2]], DATASET, CONTRACT) for o in outputs.values()] == [False, False]
    assert node_checks(actions) == [False, False]
    # The oracle accepts the correct value, so the rejection is the comparison, not the harness.
    assert python_accepts(3, [[1, 2]], DATASET, CONTRACT)


def test_both_wrong_yields_no_eligible_implementation_and_no_winner():
    request, evidence, policy = fixture()
    for index in range(2):
        for dataset in range(2):
            case(evidence, index, dataset).update(correct=False, validation_status="failed",
                                                  error="ContractViolation: output differs from the approved expected value")
    result = decide(request, evidence, policy)
    assert result["task_suitability"]["status"] == "NO_ELIGIBLE_IMPLEMENTATION"
    assert all(row["winner"] is None for row in result["dataset_comparisons"])


@pytest.mark.parametrize("language", ["python", "node"])
def test_a_forbidden_mutation_is_a_correctness_failure(language):
    contract = {**CONTRACT, "mutation": "forbidden"}
    dataset = {"args": [[2, 1]], "expected": 3}
    unchanged, mutated = [[2, 1]], [[1, 2]]  # the second candidate sorted its input in place
    if language == "python":
        assert [python_accepts(3, a, dataset, contract) for a in (unchanged, mutated)] == [True, False]
    else:
        assert node_checks([{"kind": "result", "output": 3, "args": a, "dataset": dataset, "contract": contract}
                            for a in (unchanged, mutated)]) == [True, False]


def test_a_faster_mutating_candidate_cannot_win():
    request, evidence, policy = fixture()  # candidate "a" is the faster one
    for dataset in range(2):
        case(evidence, 0, dataset).update(correct=False, validation_status="failed",
                                          error="ContractViolation: forbidden argument mutation")
    result = decide(request, evidence, policy)
    assert all(row["winner"] != "a" for row in result["dataset_comparisons"])
    assert result["candidates"][0]["task_eligibility"] == "INELIGIBLE"


@pytest.mark.parametrize("distribution", ["random", "sorted", "reversed", "duplicates"])
@pytest.mark.parametrize("seed", [0, 42, 0xFFFFFFFF])
def test_seeded_inputs_are_reproducible_and_identical_in_python_and_node(distribution, seed):
    python = python_worker.make_input(64, distribution, seed)
    assert python == python_worker.make_input(64, distribution, seed)
    node = node_data(f"console.log(JSON.stringify(w.makeInput(64, {distribution!r}, {seed})));")
    assert node == python


def test_a_different_seed_changes_the_input():
    assert python_worker.make_input(64, "random", 1) != python_worker.make_input(64, "random", 2)
