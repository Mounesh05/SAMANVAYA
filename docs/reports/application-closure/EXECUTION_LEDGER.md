# Application closure: execution ledger

Mission: `SAMANVAYA_Complete_Application_Closure` package (owner Mounesh). Ledger rows and IDs follow `tracking/`.
Nothing here is a PASS unless the row's own evidence says so. Historical results stay separate from this candidate.

## G0 — Baseline (2026-11-28)

| Item | Value |
|---|---|
| Expected baseline | `b37deadf6364d4b72e400aaedcdc414726d7567c` |
| Actual `origin/testing` | `b37deadf6364d4b72e400aaedcdc414726d7567c` (fetched 2026-11-28) |
| Ancestry (exit 0 = ancestor of testing) | b37dead 0; 8b56018 0; c5ed702 0; d4fca22 1: PR #5 merge commit on `feature/algorithm-intelligence-v2`, same tree `55c7b4b4ef82285948777e8d2bbedde461d8e8c4`, zero file changes |
| Existing closure branch | none (`feature/algorithm-intelligence-closure` not present) |
| Branch / worktree | `feature/application-closure` at `../samanvaya-app-closure`, created from `origin/testing`; upstream removed so nothing can be pushed to `testing` by accident |
| Owner's checkout | `C:/Users/shiva/Projects/SAMANVAYA` untouched |
| Toolchain | Python 3.12.15, Node 22.23.5, TypeScript 5.7.3 (image `samanvaya-test:py312-node`) |
| Quality worker | `samanvaya-quality:3` `sha256:af82a219f1d4e063fca831466b154ecc67b9532c21d85cb06e755ea49b9c49b2`. It copies `intelligence/algorithms/discovery`, so it needs a rebuild before W1 code is used by live runs |
| Isolation | disposable Mongo `samanvaya-intel-mongo` (DB `samanvaya_intel_e2e`), APIs 8041/8042, broker and Ollama relay. The real `samanvaya` DB, `samanvaya-api` and `.env` are not touched |
| GitHub | no token on the machine. A token pasted in chat was not used and should be revoked (EXT-02) |

## G2 / W1 — Shared semantic analysis and mathematical engine

### Checkpoint W1-a, `4a47c66`
- **Scope:** `discovery/complexity.py`: product normal form, shadowed builtins, generic loop progress (halving, shrinking interval, ranking function), materialized copies, mapping growth, opaque-callee space.
- **Defects:** DEF-W1-01 to DEF-W1-06 fixed.
- **Tests:** `tests/test_w1_dimension_and_progress_bounds.py` (35 cases, with negative controls), plus two justified expectation updates (D-W1-03).
- **Backend suite:** 4396 passed, 0 failed, 123 skipped (opt-in live suites).

### Checkpoint W1-b, `d04db40`
- **Scope:** JS/TS lowered into the shared IR (`benchmark_worker/lower_to_ir.cjs`, `discovery/lowered.py`). The report path uses it, and the legacy JS estimator is read-only for old records (D-W1-01). Also: emptiness tests on while loops, and pruning of unused dimension bindings.
- **Defects:** DEF-W1-07 and DEF-W1-08 fixed.
- **Tests:** `tests/test_w1_shared_ir_lowering.py` (19 cases: TS/Python equivalence, counterexamples, abstentions, line mapping, forged IR, report path, historical fallback).
- **Backend suite:** 4416 passed, 0 failed, 123 skipped.

### Independent golden run (`evidence/w1_goldens/`)

Sources are written per language for this check. Verdicts compare exponent maps, not strings.

| Run | Python | JavaScript | TypeScript |
|---|---|---|---|
| Baseline b37dead (first harness version; Python without discovery facts) | 13 pass, 4 unknown, 1 wrong (G-13) | 8 pass, 10 unknown | 8 pass, 10 unknown |
| d04db40, legacy JS estimator | 17 pass, 1 unknown | 8 pass, 10 unknown | 8 pass, 10 unknown |
| d04db40, shared engine (production path) | **17 pass, 1 unknown, 0 wrong** | **16 pass, 2 unknown, 0 wrong** | **16 pass, 2 unknown, 0 wrong** |

- Still unknown: G-10 merge sort in all three languages (DEF-W1-09), and G-11 index-head worklist in JS/TS (DEF-W1-10).
- Abstentions that are the required outcome count as pass: G-12, G-13, G-15, G-16.
- "Supported goldens must pass", so W1 is **not complete**.

### Open in W1 (next actions, in order)
1. DEF-W1-09: merge-sort recurrence, either a sound size-preserving argument or an explicit unknown with the reason.
2. I-07 test 5: a proven derived relation simplifies, and only then.
3. CFG and reaching definitions are still per-language (`control_flow.py`, `control_flow.cjs`); bring them onto the shared IR, or record why not (I-12).
4. Method summaries for custom classes (I-05), call resolution states (I-04), held-out corpus with arbitrary names.
5. Rebuild `samanvaya-quality` after the W1 changes, then live re-verification.

## Not started in this checkpoint
- G1: Phase 1 blockers. BASE-06 and CQ-27 need the owner (EXT-01). CQ-50 needs a read-only token on the machine (EXT-02). CQ-48 is local work, still to do.
- G2: W2 to W7.
- G3: Phase 3 (M0 to M4).
- G4: Application-wide (A0 to A7).
- G5: Final gate.
- Matrices: all rows remain NOT_RUN except where a row above says otherwise.

Verdict at this checkpoint: **IMPLEMENTATION_INCOMPLETE**.
