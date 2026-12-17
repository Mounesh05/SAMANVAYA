# Performance reviews

An assessment covers one employee, organization, project and review period. Use the [assessment workflow](../backend/domain/services/performance_lifecycle_service.py) to check its current state before acting on a historical score.

## Evidence and eligibility

1. Inspect the [collected evidence](../backend/intelligence/performance_evidence_collection.py) and its [validation results](../backend/intelligence/performance_evidence.py). Check the source, period and coverage for each observation.
2. Review [advisory claims](../backend/domain/services/performance_claim_service.py) against the evidence snapshot. A model suggestion cannot award employee points or approve a review.
3. Check [readiness](../backend/domain/services/performance_readiness_service.py) before interpreting a score. Missing calibration, policy approval or required evidence can block scoring. Keep unverified historical results separate from current assessments.

## Human feedback

Use the [assigned feedback page](../frontend/src/pages/feedback/AssignedFeedbackPage.jsx) to record observations. The [human review policy](../backend/intelligence/performance_human.py) requires explicit weights and evidence for each required reviewer and dimension. Missing reviewers do not transfer their weight to others. The CEO has no routine numeric contribution.

When both components are eligible, the [scoring function](../backend/intelligence/performance_scoring.py) combines 90% engineering evidence and 10% human feedback. Approval requires a separate decision by an independent reviewer.

## Assessment history

| Action | From | To | Additional gate |
|---|---|---|---|
| COLLECT | DRAFT | EVIDENCE_COLLECTING | Scoped technical administrator, independent of subject |
| VALIDATE | EVIDENCE_COLLECTING | EVIDENCE_VALIDATED | Validated measurement for the same snapshot and a calibrated scoring policy |
| ELIGIBLE | EVIDENCE_VALIDATED | SCORING_ELIGIBLE | Same frozen applicable measurement |
| CALCULATE | SCORING_ELIGIBLE | PROVISIONAL | Reproducible engineering, human and combined scores |
| REVIEW | PROVISIONAL | UNDER_REVIEW | Independent assigned qualified reviewer |
| APPROVE | UNDER_REVIEW | APPROVED | Independent reviewer and freshly rechecked measurement eligibility |
| REJECT | UNDER_REVIEW or DISPUTED | REJECTED | Independent assigned reviewer |
| CANCEL | Unapproved active states | CANCELLED | Scoped administrator |
| Appeal | Any state except CANCELLED or DISPUTED | DISPUTED | Employee covered by the assessment |
| CORRECT | DISPUTED, REJECTED, APPROVED or INSUFFICIENT_EVIDENCE | DRAFT | Explicit replacement snapshot in the exact original scope |

Each change appends a signed revision. Corrections preserve earlier decisions and reset eligibility. On a revision conflict (HTTP 409), reload the record and review the changes before submitting again. See the [lifecycle tests](../backend/tests/test_performance_lifecycle.py) for permitted transitions and retry behavior.

## Account and assignment boundaries

- Include the signed-in user in every query key. Keep drafts in memory, scoped to the account and assignment. Clear drafts on sign-out or account change.
- Offer only eligible assignments returned by the server. Reviewers cannot substitute an employee ID.
- Append corrections through the [performance API](../frontend/src/api/performance.api.js). Keep the original record intact.

## Review states

- Label historical scores as unverified and distinguish provisional results from approved ones. Leave missing scores, grades, dimensions and confidence values unset.
- Keep new observations unscored pending validation of rating criteria and sources. Require reasons for N/O, N/A and under-review states. Never prefill a rating or percentage.
- Show earlier numeric observations as read-only until the reviewer explicitly corrects them to an unscored state. Keep retired numeric controls out of review forms, including the CEO view.
- List missing calibration evidence and approvals on the readiness screen. Only the organizational approval process can authorize numeric scoring.

## Interaction checks

| Area | What to verify |
| --- | --- |
| [Selection](../frontend/src/components/common/Select.jsx) | Use native selects for employees and assignments. Check keyboard navigation. |
| [Inputs](../frontend/src/components/common/Input.jsx) and [notes](../frontend/src/components/common/Textarea.jsx) | Validate appeals and observations against the API schema. Test duplicate submissions and stale revisions. Preserve notes on failure and require a fresh review before resubmitting a conflicting revision. |
| [Status messages](../frontend/src/components/common/Toast.jsx) | Show loading, empty, failure and retry states inline. Toasts are supplemental. Distinguish sign-in and permission errors from model outages. |
| [Layout](../frontend/src/index.css) | Check page and table scrolling at narrow viewport widths. |
