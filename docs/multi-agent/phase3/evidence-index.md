# Phase 3 verification evidence

Implementation source commit: `62316bd4b5e9bd1e2b7dec39e07390c0c7693157`
Branch: `feature/multi-agent-system`
Base commit: `d75db857c9f622b25523db0d5f2e95d5170ac6cc`

| Evidence | Result | Scope and limitation |
|---|---|---|
| Full backend suite: `backend\.venv\Scripts\python.exe -m pytest -q` | **4,647 passed, 137 skipped** | Run before the final admission-lock return-path cleanup; that cleanup was then covered by the focused suite below. Existing deprecation/collection warnings remain. |
| Focused collaboration/durability suite | **103 passed** | `tests\test_pr_multi_agent.py tests\test_pr_workflow_durability.py`; includes the two independent-review regression cases. |
| Final focused workflow/API/evaluation suite | **166 passed, 8 skipped** | `tests\test_pr_multi_agent.py tests\test_pr_workflow_durability.py tests\test_pr_workflow_durability_mongo.py tests\test_intel_v4_workflow_quota.py tests\test_phase2_algorithm_evidence.py tests\test_pr_multi_agent_evaluation.py tests\test_pr_workflow_api.py`. Skips include unavailable real-Mongo coverage. |
| Controlled paired evaluation | **Passed** | Nine fixed fixtures, five paired repetitions, 45 legacy calls and 90 collaborative calls. Raw totals once per case match (TP=18, FP=3, FN=0); collaborative supported claims have FP=0 and detect all 3 typed disagreements. Scripted responses exercise real prompt builders, graph, parsers and validators; they are not live inference or independent semantic labels. See `controlled-evaluation-results.json`. |
| Frontend targeted tests, lint, and production build | **19 tests passed; lint/build passed** | The build has a pre-existing `NotFoundPage.jsx` dynamic/static import warning. No browser acceptance was run. |
| Diff hygiene | **Passed** | `git diff --check`; local source commit only. |

## Test evidence locations

- Collaboration and claim validation: `backend/tests/test_pr_multi_agent.py`
- Durable workflow, concurrency, retries, authorization and handoff lineage: `backend/tests/test_pr_workflow_durability.py`
- Mongo admission and quota contracts: `backend/tests/test_pr_workflow_durability_mongo.py`, `backend/tests/test_intel_v4_workflow_quota.py`
- Versioned synthetic Phase 2 interface: `backend/tests/test_phase2_algorithm_evidence.py`, `backend/tests/fixtures/phase2_algorithm_evidence_v1.json`
- API and controlled evaluation: `backend/tests/test_pr_workflow_api.py`, `backend/tests/test_pr_multi_agent_evaluation.py`
- Frontend trace panel: `frontend/src/components/github/ManualPRAnalysisPanel.test.jsx`

Acceptance-level dispositions are recorded in [acceptance-status.csv](acceptance-status.csv). They distinguish controlled passes from partial, live-blocked, and not-run gates.
