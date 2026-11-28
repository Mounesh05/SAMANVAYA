"""Closure W1 / AL2-CORE-10: declared units are converted exactly; metrics are never substituted.

A requirement may be declared in milliseconds or seconds (latency) and bytes, KiB or
MiB (memory). The requirement keeps what was declared; the decision policy gets the
canonical seconds / integer bytes, and evaluation compares like with like. A memory
budget on one metric (RSS) is never satisfied by evidence on another (Memray).
"""

import pytest
from pydantic import ValidationError

from domain.schemas.decision_policy import Constraint
from domain.schemas.requirement_discovery import RequirementSourceProposal, canonical_threshold
from intelligence.algorithms.decision import evaluate_decision
from test_behavioral_compatibility import passing_evidence
from test_requirement_discovery import declaration, publish, request, requirements, source  # noqa: F401

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("kind,value,unit,expected", [
    ("MAX_LATENCY", 10, "milliseconds", 0.01),
    ("MAX_LATENCY", 250, "milliseconds", 0.25),
    ("MAX_LATENCY", 2, "seconds", 2),
    ("MAX_LATENCY", 0.1, "seconds", 0.1),
    ("MAX_MEMORY", 100, "bytes", 100),
    ("MAX_MEMORY", 4, "KiB", 4096),
    ("MAX_MEMORY", 3, "MiB", 3 * 1024 * 1024),
])
def test_declared_units_convert_exactly_to_the_canonical_unit(kind, value, unit, expected):
    threshold, canonical = canonical_threshold(kind, value, unit)
    assert threshold == expected and type(threshold) is type(expected)
    assert canonical == ("seconds" if kind == "MAX_LATENCY" else "bytes")


@pytest.mark.parametrize("kind,value,unit", [
    ("MAX_LATENCY", 10, "bytes"),       # a memory unit on a latency budget
    ("MAX_MEMORY", 10, "milliseconds"),  # a time unit on a memory budget
    ("MAX_MEMORY", 1.5, "MiB"),          # memory stays integral in every unit
    ("MAX_MEMORY", 100.0, "bytes"),
    ("MAX_LATENCY", True, "seconds"),
    ("MAX_LATENCY", 10, None),
])
def test_mismatched_or_ambiguous_units_are_rejected(kind, value, unit):
    with pytest.raises(ValidationError):
        RequirementSourceProposal.model_validate(source(declaration(kind, value, unit=unit)))


def test_policy_constraints_stay_canonical_only():
    with pytest.raises(ValidationError):
        Constraint(id="c", type="MAX_LATENCY", threshold=10, unit="milliseconds", metric="elapsed_invocation_seconds",
                   evaluation_policy="MAX_OBSERVED_INVOCATION", source_reference="policy")


async def latency_decision(requirements, threshold_ms, observed_seconds):
    await publish(requirements, source(declaration("MAX_LATENCY", threshold_ms, unit="milliseconds")))
    prepared = await requirements.prepare(request())
    constraint = prepared["decision_policy"]["constraints"][0]
    established = prepared["requirements_discovery"]["established"][0]
    evidence = passing_evidence(prepared)
    for row in evidence["results"]:
        for case in row["cases"]:
            case["timings_seconds"] = [observed_seconds] * prepared["repetitions"]
    return constraint, established, evaluate_decision(prepared, evidence, prepared["decision_policy"])


async def test_a_millisecond_budget_fails_a_slower_observation(requirements):
    # Before conversion, 0.02 s against a raw "10" would have passed.
    constraint, established, decision = await latency_decision(requirements, 10, 0.02)
    assert (constraint["threshold"], constraint["unit"]) == (0.01, "seconds")
    assert (established["value"], established["unit"]) == (10, "milliseconds")  # the declaration is preserved
    assert all(c["task_eligibility"] == "INELIGIBLE" for c in decision["candidates"])


async def test_a_millisecond_budget_passes_a_faster_observation(requirements):
    _, _, decision = await latency_decision(requirements, 10, 0.005)
    assert all(c["task_eligibility"] == "ELIGIBLE" for c in decision["candidates"])


@pytest.mark.parametrize("observed,expected", [(2 * 1024 * 1024, "ELIGIBLE"), (2 * 1024 * 1024 + 1, "INELIGIBLE")])
async def test_a_mebibyte_budget_is_evaluated_in_bytes_at_the_boundary(requirements, observed, expected):
    await publish(requirements, source(declaration("MAX_MEMORY", 2, unit="MiB")))
    prepared = await requirements.prepare(request())
    assert prepared["decision_policy"]["constraints"][0]["threshold"] == 2 * 1024 * 1024
    evidence = passing_evidence(prepared)
    for row in evidence["results"]:
        for case in row["cases"]:
            case["memory_bytes"] = observed
    decision = evaluate_decision(prepared, evidence, prepared["decision_policy"])
    assert all(c["task_eligibility"] == expected for c in decision["candidates"])


async def test_an_rss_budget_in_mebibytes_is_not_satisfied_by_memray_evidence(requirements):
    await publish(requirements, source(declaration("MAX_MEMORY", 1, unit="MiB", metric="rss_peak_bytes")))
    prepared = await requirements.prepare(request())
    decision = evaluate_decision(prepared, passing_evidence(prepared), prepared["decision_policy"])
    assert all(c["task_eligibility"] == "UNVERIFIED" for c in decision["candidates"])
    assert decision["unverified_requirements"]
