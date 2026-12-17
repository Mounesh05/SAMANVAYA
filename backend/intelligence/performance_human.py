"""Deterministic human aggregation; callers must establish policy/evidence authority.

No public API accepts approved policies, validated_dimensions or E from a client.
This function performs arithmetic, not approval of an employee assessment.
"""

from decimal import Decimal, localcontext

from domain.models.performance_human import EligibleHumanReview, HumanAggregation, HumanPolicy
from domain.models.performance_scoring import ScoreValue
from intelligence.performance_scoring import combine_scores

_TEAM_DIMENSIONS = ("communication", "collaboration", "follow_through", "mentoring")
_HR_DIMENSIONS = ("professional_conduct", "workplace_ethics", "policy_compliance", "mandatory_learning",
                  "workplace_accountability")
UNIVERSAL_ROLE_WEIGHTS = {"LEAD": Decimal("0.35"), "PM": Decimal("0.20"), "HR": Decimal("0.20"),
                          "QA": Decimal("0.15"), "DEVOPS": Decimal("0.10")}
# Developer peers review in the feedback flow; they are not a governed HumanPolicy role.
PEER_REVIEW_WEIGHT = Decimal("0.10")
_ANCHORS = tuple({"rating": n, "score": (n - 1) * 25, "evidence_required": n in (1, 2, 5),
                  "description": d} for n, d in enumerate(
    ("Consistently below expectations", "Sometimes below expectations", "Meets expectations",
     "Exceeds expectations", "Exceptional, role-model level"), start=1))


def anchor_score(rating: int) -> int:
    """The universal 1-5 rating anchors on the 0-100 scale: 1 -> 0, 3 -> 50, 5 -> 100."""
    return (rating - 1) * 25


def universal_human_policy(subject_role="DEVELOPER") -> HumanPolicy:
    """The organisation-wide approved policy: every project and subject role uses it."""
    def dimensions(names):
        return [{"dimension": d, "weight": Decimal(1) / len(names), "anchors": _ANCHORS} for d in names]
    return HumanPolicy(policy_id="universal-human-policy", version="1", subject_role=subject_role or "DEVELOPER",
        status="APPROVED", role_completeness="SUBMITTED_ROLES",
        roles=[{"role": r, "weight": Decimal(w), "dimensions": dimensions(_HR_DIMENSIONS if r == "HR" else _TEAM_DIMENSIONS)}
               for r, w in UNIVERSAL_ROLE_WEIGHTS.items()])


def aggregate_human_reviews(policy: HumanPolicy | None, reviews: tuple[EligibleHumanReview, ...],
                            engineering: ScoreValue | None = None) -> HumanAggregation:
    policy = HumanPolicy.model_validate(policy) if policy is not None else None
    reviews = tuple(EligibleHumanReview.model_validate(r) for r in reviews)
    missing = []
    if policy is None or policy.status != "APPROVED":
        return HumanAggregation(status="POLICY_PENDING", policy_id=policy.policy_id if policy else None,
            policy_version=policy.version if policy else None,
            missing_requirements=("Approved applicable human policy, reviewer weights, anchors and completeness rules",),
            calculation=combine_scores(engineering, None))
    required = tuple(rule.role for rule in policy.roles)
    submitted = tuple(dict.fromkeys(r.role for r in reviews))
    rules = policy.roles
    if policy.role_completeness == "SUBMITTED_ROLES":
        rules = tuple(rule for rule in policy.roles if rule.role in submitted)
        if not rules:
            missing.append("At least one eligible review from a policy role is required")
    total = sum((rule.weight for rule in rules), Decimal(0)) or Decimal(1)
    if len({r.reviewer_id for r in reviews}) != len(reviews):
        missing.append("One independent reviewer per role; duplicate reviewer influence is unresolved")
    if len({r.role for r in reviews}) != len(reviews):
        missing.append("Duplicate reviewer roles require an approved resolution")
    if any(r.role not in required for r in reviews):
        missing.append("Review role is outside the approved policy")
    # Bound precision by actual input sizes; never round intermediate H.
    numbers = [n for r in policy.roles for d in r.dimensions for n in (r.weight, d.weight, *(a.score for a in d.anchors))]
    with localcontext() as context:
        context.prec = max(50, sum(len(n.as_tuple().digits) + abs(n.as_tuple().exponent) for n in numbers) + 10)
        human = Decimal(0)
        for rule in rules:
            matches = [r for r in reviews if r.role == rule.role]
            if len(matches) != 1:
                missing.append(f"{rule.role}: exactly one eligible assigned review required")
                continue
            review = matches[0]
            if review.eligibility != "ELIGIBLE":
                missing.append(f"{rule.role}: current reviewer/assignment eligibility not established")
            # SUBMITTED_ROLES: a reviewer rates what they observed; unobserved or inapplicable
            # dimensions are left out and the role's dimension weights renormalise. Disputes still block.
            partial = policy.role_completeness == "SUBMITTED_ROLES"
            expected = {d.dimension for d in rule.dimensions}
            if not partial and ({o.dimension for o in review.observations} != expected
                                or len(review.observations) != len(expected)):
                missing.append(f"{rule.role}: assigned policy dimensions are incomplete or duplicated")
            if any(o.dimension not in expected for o in review.observations):
                missing.append(f"{rule.role}: review rates dimensions outside the policy")
            role_score, role_weight = Decimal(0), Decimal(0)
            for dimension in rule.dimensions:
                observations = [o for o in review.observations if o.dimension == dimension.dimension]
                if partial and (not observations or observations[0].state in {"NOT_OBSERVED", "NOT_APPLICABLE"}):
                    continue
                if len(observations) != 1 or observations[0].state != "OBSERVED":
                    missing.append(f"{rule.role}/{dimension.dimension}: observed assessment or approved resolution required")
                    continue
                observation = observations[0]
                if dimension.dimension not in review.validated_dimensions:
                    missing.append(f"{rule.role}/{dimension.dimension}: evidence validation required")
                    continue
                anchor = next((a for a in dimension.anchors if a.rating == observation.rating), None)
                if anchor is None:
                    missing.append(f"{rule.role}/{dimension.dimension}: rating is outside the approved scale")
                    continue
                role_score += dimension.weight * anchor.score
                role_weight += dimension.weight
            if role_weight:
                human += rule.weight * role_score / role_weight
            elif partial:
                missing.append(f"{rule.role}: at least one observed dimension is required")
        # Renormalise once at the end (total is 1 for ALL_ROLES policies).
        h = ScoreValue(unit="PERIOD_0_100", value=human / total) if not missing else None
    calculation = combine_scores(engineering, h)
    if engineering is None:
        missing.append("Validated engineering measurement E on the PERIOD_0_100 scale")
    return HumanAggregation(status="INCOMPLETE" if missing else "COMPLETE", policy_id=policy.policy_id,
        policy_version=policy.version, required_roles=required, submitted_roles=submitted,
        missing_requirements=tuple(missing), calculation=calculation)
