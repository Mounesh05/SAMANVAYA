"""Closure W1 / AL2-CORE-12: with no objective there is no winner, only the non-dominated options.

A candidate is dominated only when another is no slower (time differences at or below
the practical threshold are ties) and no larger, and strictly better on one of them.
Dominance is assessed only on stable timing and a tracked-allocation peak shared by
every eligible candidate; otherwise it is not assessed and nothing is dropped.
"""

import copy

import pytest

from test_deterministic_decision import PEAK_TRACKED, case, decide, fixture, unavailable

TRADEOFF = {"id": "no-objective", "version": "1"}


def three(times, memories):
    request, evidence, _ = fixture()
    request["candidates"].append({**request["candidates"][0], "name": "c"})
    evidence["environment"]["workers"].append({"candidate": "c", "runtime": "test", "platform": "test"})
    third = copy.deepcopy(evidence["results"][0])
    third["candidate"] = "c"
    evidence["results"].append(third)
    for index, (seconds, peak) in enumerate(zip(times, memories)):
        for row in evidence["results"][index]["cases"]:
            row.update(timings_seconds=[seconds] * 3, memory_bytes=peak, memory_metric=PEAK_TRACKED)
    return request, evidence


def comparisons(request, evidence):
    return decide(request, evidence, TRADEOFF)["dataset_comparisons"]


def test_a_speed_memory_tradeoff_keeps_both_options_and_names_no_winner():
    request, evidence = three([1, 2, 3], [300, 100, 400])  # a fast/large, b slow/small, c slower and larger than both
    for row in comparisons(request, evidence):
        assert row["winner"] is None and row["status"] == "MULTIPLE_ELIGIBLE"
        assert row["eligible_candidates"] == ["a", "b", "c"]
        assert row["non_dominated_candidates"] == ["a", "b"]
        assert "no objective selects a winner" in row["tradeoff_basis"]


def test_one_option_dominating_the_rest_is_still_not_a_winner():
    request, evidence, _ = fixture()  # a is faster and smaller than b
    for row in comparisons(request, evidence):
        assert row["non_dominated_candidates"] == ["a"] and row["winner"] is None


def test_a_time_difference_within_the_practical_threshold_is_a_tie():
    request, evidence = three([1.0, 1.04, 2.0], [200, 100, 300])  # a is 4% faster: a tie on time, so b dominates a
    row = comparisons(request, evidence)[0]
    assert row["non_dominated_candidates"] == ["b"]


def test_equal_options_do_not_dominate_each_other():
    request, evidence = three([1, 1, 1], [100, 100, 100])
    assert comparisons(request, evidence)[0]["non_dominated_candidates"] == ["a", "b", "c"]


@pytest.mark.parametrize("change", ["memory_unavailable", "rss_metric", "unstable_timing"])
def test_dominance_is_not_assessed_without_comparable_stable_evidence(change):
    request, evidence, _ = fixture()
    target = case(evidence, 1, 0)
    if change == "memory_unavailable":
        unavailable(target, "memory")
    elif change == "rss_metric":
        target["memory_metric"] = "rss_peak_bytes"
    else:
        target["timings_seconds"] = [1, 2, 9]
    row = decide(request, evidence, TRADEOFF)["dataset_comparisons"][0]
    # Optional measurements do not change eligibility, so both remain options and none is dropped.
    assert row["winner"] is None and row["status"] == "MULTIPLE_ELIGIBLE"
    assert row["non_dominated_candidates"] is None and "not assessed" in row["tradeoff_basis"]


def test_an_objective_keeps_its_existing_winner_logic_and_adds_no_tradeoff_set():
    request, evidence, policy = fixture()
    row = decide(request, evidence, policy)["dataset_comparisons"][0]
    assert row["winner"] == "a" and "non_dominated_candidates" not in row
