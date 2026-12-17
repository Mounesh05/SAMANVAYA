"""Deterministic, auditable contribution scoring, with evidence areas per role.

No LLM. Each person is scored on the work their role does, against the work that was
actually there to do:

    target = the area's cap, or the person's fair share of the available work if that is less,
             but never below the area's floor
    points = area weight x min(1, done / target)

A target of 0 (no incidents, nothing blocked) means there was nothing to do: the area is left out
and the others carry the weight. Evidence that could not be read is left out too, and reported.
"""

from typing import Any, Dict, Optional

# role -> area -> (display name, weight, cap for a quarter, floor)
# Areas with a floor are the core of the role: they always count.
ROLE_AREAS = {
    "DEVELOPER": {
        "delivery": ("Accepted tasks", 45, 12, 4),
        "reviewed_code": ("Merged work approved by a teammate", 30, 8, 0),
        "code_reviews": ("Teammates' pull requests reviewed", 25, 10, 0),
    },
    "QA": {
        "sign_offs": ("Work passed or sent back in review", 40, 20, 0),
        "testing": ("Test cases run and confirmed defects", 40, 15, 5),
        "delivery": ("Accepted tasks", 20, 12, 0),
    },
    "DEVOPS": {
        "delivery": ("Accepted tasks", 40, 12, 4),
        "incidents": ("Incidents resolved", 30, 5, 0),
        "release_decisions": ("Releases approved or held", 30, 10, 0),
    },
    "LEAD": {
        "team_delivery": ("Accepted tasks per team member", 40, 12, 4),
        "reviews": ("Work signed off, reviewed or merged for others", 30, 20, 0),
        "unblocking": ("Blocked work unblocked", 30, 5, 0),
    },
}


def calculate_contribution_credit(role: str, evidence: Dict[str, Optional[Dict[str, float]]]) -> Dict[str, Any]:
    """0-100 from {area: {"done", "available", "count"?}}; an area of None could not be read.

    "count" is the number of records behind "done" when they differ (averages, weighted items).
    """
    areas, missing, counts = [], [], {}
    for key, (name, weight, cap, floor) in ROLE_AREAS[role].items():
        area = {"key": key, "name": name, "max": weight, "points": None, "done": None, "target": None}
        areas.append(area)
        measure = evidence.get(key)
        if measure is None:
            missing.append(key)
            area["status"] = "missing"
            continue
        done = measure["done"]
        target = max(floor, min(cap, measure["available"]))
        counts[key] = int(measure.get("count", done))
        area.update(done=round(done, 2), target=round(target, 2), status="scored" if target else "nothing_to_do")
        if target:
            area["points"] = round(weight * min(1.0, done / target), 2)
    scored = [area for area in areas if area["points"] is not None]
    measurable = sum(area["max"] for area in scored)
    records = sum(counts.values())
    if records < 5 or sum(a["max"] for a in areas if a["status"] == "missing") >= 50:
        confidence = "low"
    else:
        confidence = "medium" if missing or records < 15 else "high"
    return {
        "methodology_version": "contribution-v5-objective",
        "role": role,
        "score": round(sum(area["points"] for area in scored) / measurable * 100, 2) if measurable else 0.0,
        "confidence": confidence,
        "components": {area["key"]: area["points"] for area in areas},
        "areas": areas,
        "evidence_counts": counts,
        "missing_evidence": missing,
        # Gate: no recorded work at all means there is nothing to judge.
        "evidence_sufficient": any(area["done"] for area in scored),
        "is_advisory_only": True,
    }


EVIDENCE_POINTS = 90.0
REVIEWER_POINTS = 10.0
# v5: same 90/10 split, but the 90 now comes from role-specific areas measured against available work
# (v4 scored every role like a developer); never compare scores across versions.
SPLIT_METHODOLOGY_VERSION = "contribution-v5-role-evidence90-reviewer10"


def combine_evidence_and_reviews(objective_credit: Dict[str, Any], human_score: float | None = None) -> Dict[str, Any]:
    """Final score = evidence (0-100 scaled to 90 points) + reviewer feedback (0-100 scaled to 10 points).

    With no submitted reviews the reviewer part is pending and adds nothing; it is never
    estimated and the evidence part is never scaled up to fill the gap. The AI adds no points.
    Without sufficient evidence no score is given: reviewers alone cannot produce one.
    """
    sufficient = objective_credit.get("evidence_sufficient", True)  # records stored before the gate count as sufficient
    objective_score = max(0.0, min(100.0, float(objective_credit.get("score", 0))))
    evidence_points = round(objective_score / 100.0 * EVIDENCE_POINTS, 2)
    reviewed = human_score is not None and sufficient
    human = max(0.0, min(100.0, float(human_score))) if reviewed else None
    reviewer_points = round(human / 100.0 * REVIEWER_POINTS, 2) if reviewed else None

    components = dict(objective_credit.get("components", {}))
    components.update({
        "objective_score": round(objective_score, 2),
        "human_score": round(human, 2) if reviewed else None,
        "evidence_points": evidence_points,
        "reviewer_points": reviewer_points,
    })
    result = dict(objective_credit)
    result.update({
        "methodology_version": SPLIT_METHODOLOGY_VERSION,
        "score": round(evidence_points + (reviewer_points or 0.0), 2),
        "status": "scored" if sufficient else "insufficient_evidence",
        "components": components,
        "is_advisory_only": True,
    })
    return result
