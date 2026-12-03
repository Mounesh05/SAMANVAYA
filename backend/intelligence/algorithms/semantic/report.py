"""Canonical complexity record produced by the shared semantic engine.

Canonical confidence contract (I-14 / SEM-09): ``confidence`` is one of
``"high" | "medium" | "low"`` when a bound (exact or conditional) is reported
and ``None`` when no bound is claimed. The string ``"none"`` is never emitted.
"""

from __future__ import annotations

from .algebra import Sym, big_o, canonical, render
from .cost import LETTERS, METHOD, Analyzer, _Abort
from .ir import IR_VERSION, IRValidationError, validate_module

LIMITATIONS = (
    "Static source-only bound derived from the shared semantic IR; it is not a measurement.",
    "Each symbol denotes a dimension identity (cardinality, magnitude, vertices, edges or opaque callee cost); "
    "bindings and provenance are listed separately and never inferred from variable names.",
    "Library costs use documented runtime bounds; unresolved callees, dynamic dispatch and unsupported syntax "
    "make the bound conditional or unknown.",
    "Worst case unless a term is labelled expected (hash assumptions) or amortized.",
)


def unknown_record(language, reason, *, ir_version=IR_VERSION):
    return {
        "method": METHOD, "ir_version": ir_version, "language": language, "status": "unknown",
        "time_complexity": None, "time_bound": None, "time_tight": None,
        "space_complexity": None, "output_space": None, "space_status": "unknown",
        "dimensions": [], "dimension_bindings": {}, "dimension_details": [], "terms": [],
        "excluded_dimensions": [], "derivation": [], "assumptions": [], "cases": [],
        "evidence_refs": [], "evidence": [], "call_resolution": [], "confidence": None,
        "unknown_reasons": [reason], "limitations": list(LIMITATIONS), "canonical": None,
    }


def _letters(analyzer, terms):
    used = []
    for term in terms:
        for dim in sorted(term.dimensions(), key=lambda d: list(analyzer.dims).index(d) if d in analyzer.dims else 999):
            if dim not in used:
                used.append(dim)
    letters, index = {}, 0
    for dim in sorted(used, key=lambda d: list(analyzer.dims).index(d) if d in analyzer.dims else 999):
        if dim.startswith("opaque:"):
            letters[dim] = dim.split(":", 1)[1]
            continue
        if index >= len(LETTERS):
            letters[dim] = dim
            continue
        letters[dim] = LETTERS[index]
        index += 1
    return letters


def analyze(module: dict, qualified: str) -> dict:
    language = (module or {}).get("language") or "unknown"
    try:
        validate_module(module)
    except IRValidationError as error:
        return unknown_record(language, f"IR rejected: {error}")
    if qualified not in module["functions"]:
        return unknown_record(language, "function is not present in the analysed IR")
    analyzer = Analyzer(module, qualified)
    try:
        result = analyzer.analyze_function(qualified)
    except _Abort as error:
        return unknown_record(language, str(error))
    except RecursionError:
        return unknown_record(language, "analysis recursion bound reached")
    if module.get("truncated"):
        analyzer.unknown_reasons.append("Source IR was truncated; analysis covers only the lowered functions.")

    time, space, output = result.time, result.space, result.output
    letters = _letters(analyzer, [t for t in (time, space, output) if not t.is_unknown])
    describe = lambda d: analyzer.dims.get(d, {}).get("description", d)
    opaque_in_time = any(d.startswith("opaque:") for d in time.dimensions())
    if time.is_unknown:
        status = "unknown" if space.is_unknown else "partial"
    elif opaque_in_time or analyzer.type_assumed:
        status = "conditional"
    elif space.is_unknown:
        status = "partial"
    else:
        status = "estimated"

    def describe_term(term):
        out = []
        for mono, evidence in sorted(term.monos.items(), key=lambda item: str(item[0])):
            if not mono:
                continue
            out.append({
                "expression": render(Sym({mono: evidence}), letters),
                "dimensions": [letters.get(d[0], d[0]) for d in mono],
                "evidence": sorted(evidence),
            })
        return out

    cases = sorted(analyzer.cases) or ["worst"]
    dimension_details = []
    for identity, letter in letters.items():
        meta = analyzer.dims.get(identity, {})
        dimension_details.append({"symbol": letter, "identity": identity, "kind": meta.get("kind", "opaque"),
                                  "source": meta.get("source"), "description": meta.get("description", identity)})
    function = module["functions"][qualified]
    used_sources = {d.get("source") for d in dimension_details}
    excluded = [{"name": p["name"], "reason": "no operation on the analysed paths depends on this input"}
                for p in function.get("params") or []
                if p["name"] not in used_sources and p["name"] not in ("self", "this")]
    space_status = "unknown" if space.is_unknown else ("conditional" if analyzer.space_conditional else "estimated")
    if status in ("estimated",):
        degree = max((sum(e[2] for e in m) for m in time.monos), default=0)
        confidence = "high" if not analyzer.assumptions or degree <= 2 else "medium"
        if "expected" in cases or space_status == "conditional":
            confidence = "medium"
    elif status in ("conditional", "partial"):
        confidence = "low"
    else:
        confidence = None
    tight = (not time.is_unknown) and time.tight and status == "estimated"
    body = render(time, letters)
    record = {
        "method": METHOD, "ir_version": IR_VERSION, "language": language, "status": status,
        "time_complexity": big_o(time, letters),
        "time_bound": None if time.is_unknown else ("tight" if tight else "upper"),
        "time_tight": f"Θ({body})" if tight and body else None,
        "space_complexity": big_o(space, letters),
        "output_space": big_o(output, letters),
        "space_status": space_status,
        "dimensions": [letters[d] for d in letters if not d.startswith("opaque:")],
        "dimension_bindings": {letters[d]: describe(d) for d in letters},
        "dimension_details": dimension_details,
        "terms": describe_term(time) if not time.is_unknown else [],
        "excluded_dimensions": excluded,
        "derivation": list(analyzer.derivation),
        "assumptions": list(analyzer.assumptions),
        "cases": cases,
        "evidence_refs": sorted({e["line"] for e in analyzer.evidence.values() if e.get("line")}),
        "evidence": list(analyzer.evidence.values())[:64],
        "call_resolution": analyzer.calls,
        "confidence": confidence,
        "unknown_reasons": list(analyzer.unknown_reasons) if status != "estimated" else [],
        "limitations": list(LIMITATIONS),
        "canonical": {
            "time": _canon(time, describe), "space": _canon(space, describe), "output": _canon(output, describe),
        },
    }
    if status == "estimated" and analyzer.unknown_reasons:
        record["unknown_reasons"] = []
    return record


def _canon(term, describe):
    form = canonical(term, describe)
    if form is None:
        return None
    return sorted([list(map(list, mono)) for mono in form])
