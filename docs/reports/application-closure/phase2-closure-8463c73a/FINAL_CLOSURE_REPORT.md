# Phase 2 engineering closure — 8463c73a

- **Verdict: NOT READY.** Ready for owner review, not for publication. One P0 check is BLOCKED (SEM-11 CI JUnit upload) and two P0 browser checks are NOT_RUN (AL2-UI-09, AL2-UI-12).
- **Implementation completeness:** complete for the scope worked in this session. Known limits are listed below.
- **Independent verification:** not done. The same agent implemented the work and verified it.
- **Manual acceptance:** pending the owner.
- **Publication:** none. There were no pushes, merges or remote GitHub writes.

## Identity

| Item | Value |
|---|---|
| Branch | `feature/algorithm-intelligence-phase2` (local only) |
| Candidate | `8463c73a` |
| Commits this session | `add4c8c6`, `a3ceb7fb`, `e486cb45`, `e21bcfa1`, `4b81fff8`, `8463c73a` (13 files, +970/−38 since `57ed7bc3`) |
| Ancestry | No merge base with local `main` (unrelated histories). The audit diffs trees directly. |
| Worktree | Clean apart from pre-existing untracked files (`.phase1-*`, review zips, `independent-final-acceptance/`, `WINDOWS_COMPATIBILITY_REVIEW.md`). None were touched. |

## Changes

### Engine (semantic cost)
- **New proof module:** `semantic/conservation.py`, an exact integer linear-form proof that recursive helpers conserve list size. Merge sort now gets O(n log n) time and O(n) space in Python, JavaScript and TypeScript.
- **Untyped parameters:** list methods called on an untyped parameter use the list model, and the result is marked `conditional` with a stated assumption.
- **Recursive results:** a collection returned by a recursive call is no longer treated as a scalar. This fixes D-06, an unsound O(n log n) bound.
- **Lazy-deletion DFS:** DFS that marks nodes on pop is bounded O(V+E) only when its push sites are also guarded. Code that forgets to mark, never marks, or pushes from a nested loop stays unknown.
- **Two-stack queue drains:** bounded with amortized accounting.
- **Set methods:** `discard` and `clear` are modelled as shrinking the set.
- **Re-analysis on engine change:** `ANALYSIS_REVISION` now includes a fingerprint of the engine source, so PR revisions are re-analysed when the engine changes (D-07).

### UI
- Literal `?` separators restored to `·` in 4 places (D-02).
- Timings shown to 3 significant figures (D-04).
- A slow age-bucket test was given an explicit timeout.

## Acceptance counts

| Sheet | PASS | PARTIAL | FAIL | BLOCKED | NOT_RUN |
|---|---|---|---|---|---|
| Original matrix (133) | 116 | 14 | 0 | 1 | 2 |
| Supplemental (20) | 15 | 5 | 0 | 0 | 0 |
| Review issues (16) | 15 | — | 0 | 1 | 0 |

- Unit (`U`) rows are mapped by area to named, passing test files. Per-row traceability was not audited individually, and each such row says so in its limitations.
- A high count does not mean the work is complete. Each PARTIAL row states its gap.

## Semantic engine

**Goldens.** G-01..G-18 pass in Python, JavaScript and TypeScript (`test_semantic_golden`).

**Held-out corpus.** 31 unfamiliar functions (15 Python, 8 JavaScript, 8 TypeScript):

| Result | Count |
|---|---|
| Correct | 29 (`fibSlow` gives the tighter O(φ^n)) |
| Abstained | 2 (two-pointer loop; digit-division loop) |
| Underestimates | 0 |
| Other wrong | 0 |

Caveat: the labels were fixed before the run, but they were written by the implementer, so they are not independent.

**Known limits.**
- An iterator-stack DFS (`has_dependency_cycle`) stays unknown.
- The two-stack drain's space bound is sound but loose (O(n²)).
- Two-pointer loops and loops that divide a value toward zero abstain.

## Modes, contracts and decisions (live, disposable DB `samanvaya_e2e_20261203`)

**Comparison run.**
- A wrong but fast candidate fails the independent oracle, is marked INELIGIBLE and is never selected.
- No global winner is declared.

**Standalone run.** Shows eligibility only, with no winner or speed-up.
- Defect D-03 (open): a single candidate with unknown requirements is labelled `CONDITIONAL_COMPARISON`.

**Contract approval.**

| Attempt | Result |
|---|---|
| Author approves own contract | 403 |
| Peer developer approves | 403 |
| Approval with a stale fingerprint | 409 |
| LEAD approves | APPROVED |
| Re-propose the same version | 409 (versions are immutable) |

**Approved run.** COMPATIBLE_WITHIN_TESTED_CONTRACT.

**Revoked or unapproved contract.** The run is UNVERIFIED, with zero results and no execution (checked in the database).

**Measurements.**
- Isolated Docker worker with network none.
- Pinned image digests.
- 5–7 raw samples per case.
- Memray memory metric for Python and Node heap usage for JS/TS.
- The empirical growth fit abstained (inconclusive) on tiny workloads.

## AI (Ollama `qwen2.5-coder:3b`, local)

**What the model sees.** Only allow-listed engine fields, no source. A live check found that injected instructions and a synthetic credential reached neither the model evidence nor the logs.

**Results.**

| Route | Outcome |
|---|---|
| PR #6 | Completed, with grounded observations |
| Comparison and standalone | Withheld by the validator (hallucinated fields) |

**Model unavailable.** The report shows as incomplete, the deterministic results stay, and "Retry AI only" is offered (checked in the browser).

**Defect D-01 (open).** The accepted PR #6 summary contradicts its own evidence ("no bounds" while citing O(1)). The validator checks grounding, not meaning, and the 3B model is weak.

## API/UI (real browser, Chromium; candidate frontend :5174 → backend :8010)

**Passed:**
- Navigation item, route, refresh/back and deep links.
- Real TaskFlow function names.
- Unknown bound shown explicitly.
- Blocked benchmark state.
- AI incomplete state with retry.
- Unrelated functions shown as separate standalone assessments.
- Incorrect candidate shown as ineligible.
- No-source PR.
- Code Quality page has no algorithm panels, only a link.
- 360px width with no overflow; visible focus.
- Foreign tenant is denied with nothing leaked.
- No raw JSON in the default views.
- No page errors.

**Not run:** UI-09 (truncated source) and UI-12 (incomparable measurements). There was no live fixture for either; component tests only.

**Open:** D-05, nested `<main>` landmarks.

## PR flow (TaskFlow `Mounesh05/taskflow-samanvaya-lab`, read-only)

**Webhooks.** A bad signature gets 401. Signed deliveries are accepted, and an exact duplicate is reported as a duplicate.

**PR results.**

| PR | Status | Detail |
|---|---|---|
| #4 | Current run `PRI-18B7314216A9B74F7B0E6F7A` on the final engine; three history runs preserved | `schedule_with_heap` O(n log n), `repeated_sort` O(n² log n), BFS/DFS O(n+m), cycle check unknown |
| #5 | insufficient_evidence | — |
| #6 | completed | Historical after the engine fingerprint changed |
| #7 | insufficient_evidence | — |
| #8 | unsupported | No source changes |

## Security and recovery

**Tenant isolation.** A foreign read, approval, retry or write returns the same 404 as a missing ID, and an unauthenticated call returns 401.

**Live Docker opt-in suite.** Sandbox limits and network isolation pass.

**Real `mongod` tests.** Deduplication and restart recovery pass.

**Data at rest (SAFE-06 PARTIAL).** Candidate source, including any secret pasted into it, is stored in plain form. It is the tenant's own execution input and is returned only to that tenant.

## Regression (at the final code)

| Suite | Result |
|---|---|
| Backend | 4669 passed, 137 skipped (opt-in) |
| Backend with Docker and Mongo opt-ins | 4791 passed, 15 skipped, 0 failed |
| Frontend (Vitest) | 539/539 |
| Vite build | ok |
| oxlint | exit 0, with 24 warnings (15 only-export-components, 5 no-unused-vars, 3 set-state-in-effect, 1 no-control-regex), none in files changed this session |

**Remaining 15 skips:**
- POSIX-only symlink/FIFO tests (4)
- Live model (5)
- GitHub tunnel or TaskFlow opt-ins (3)
- Isolated quality worker, release Mongo and disposable Mongo (3)

**Two environment notes:**
- Vitest fails with "failed to find the runner" when it is started from a lowercase `m:` path or through the RTK wrapper. Run it from `M:\`.
- CI was not run (SEM-11).

## Outgoing audit

**Secret scan.** The tree diff against `main` has 67 credential-pattern hits, all in tests and docs (fixture keys and AWS example keys). The `.env.example` files contain placeholders only, and no logs or E2E credentials are committed.

**Migration.** None needed. Old PR results stay as history, and the next analysis creates a fresh current run.

**Rollback.** Revert this session's commits.

**Owner steps:**
1. Review the diff.
2. Run the CI workflow with JUnit upload (SEM-11).
3. Optionally seed UI-09 and UI-12 cases and recheck them.
4. Decide on D-01, D-03 and D-05.
5. Push and merge only after approval.

## Ledgers

All files are in the same folder as this report:
- `phase2_acceptance_matrix.csv`
- `supplemental_checks.csv`
- `review_issue_closure.csv`
- `defect_ledger.csv`
- `blockers.csv`
- `evidence_index.csv` (32 artifacts with SHA-256)
- `counts.json`

The evidence artifacts themselves stay in the session scratchpad. They are not committed, because the E2E state file holds disposable credentials.
