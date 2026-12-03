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

## Follow-up verification on 2026-12-03

Implementation: `4d840ac7670913e557f4f3b2a7c55de0d2cac1a4`.

| Evidence | Result | Scope |
|---|---|---|
| Focused backend workflow, API, quota, synthetic Phase 2, evaluation, and durability suite | **172 passed, 4 skipped** | Disposable standalone MongoDB 8.3 on loopback port 27021. All four skips require actual model inference. Real storage tests covered duplicate intake, server-time fencing, separate-process abrupt exit after Code persistence, competing workers, and ASGI API polling. All GitHub and model evidence was controlled. |
| Frontend PR workflow, task delivery and API suites | **35 passed** | Vitest native config and thread pool, with historical display coverage. Production build and scoped Oxlint passed. Browser acceptance remains open. |
| Backend static gate | **Passed** | Ruff `E9,F63,F7,F82` for changed Python files, and `git diff --check`. |
| Isolated HTTP smoke | **Passed** | Actual backend readiness on 8001 and frontend index on 5174 returned HTTP 200. The frontend proxy forwarded the anonymous workflow request and received HTTP 401. A fresh MongoDB instance ran on 27020 with an isolated database, and all smoke services were stopped. |
| Frozen controlled evaluation rerun | **Passed** | Nine fixtures, five paired repetitions, 45 legacy and 90 collaborative scripted calls. Both raw tiers had 18 TP, 3 FP, and 0 FN. The collaborative supported tier had 18 TP, 0 FP, and 0 FN, with all 3 seeded disagreements detected. No unsupported promotions. Raw receipt lives at `%TEMP%/phase3-4d840ac-controlled-evaluation.json`, SHA-256 `651e3565944c646d7b042c1a7cb53189f13d08435f1f15e94474987b54a9baed`. The previous committed receipt remains available. |

The full 60-row matrix retains outstanding live and owner-dependent gates. The current matrix records 19 PASS, 24 PARTIAL, and 17 BLOCKED. The MongoDB tests used standalone storage and scripted inference.

The full backend run ended at 75% with no final summary. A fail-fast isolated rerun reported **548 passed, 3 skipped, 1 failed** before stopping at `tests/test_algorithm_benchmark_service.py::test_cancel_queued_duplicate_does_not_fail_running_owner`. The unchanged test reached an Ollama transport call and exceeded its two-second wait. With an isolated HTTP test double returning an immediate 503, **all 54 Algorithm benchmark service tests passed**. Phase 3 did not change the benchmark service, specialist, or its tests. This is a controlled preservation check. The full-suite gate remains partial.
