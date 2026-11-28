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

### Checkpoint W1-c, `ac7969c` and `d1f50be`
- **Scope:**
  - Halving divide-and-conquer recurrences by the master theorem. The bound is conditional on each recursive call returning at most its argument's size, so confidence is "low".
  - Index-head worklists with a visited guard.
  - Proven derived sizes share a dimension; unproven relations keep two.
  - The rule registry is frozen, and rules can't pair functions (D-W1-04).
- **Defects:** DEF-W1-09, DEF-W1-10 and DEF-W1-11 fixed.

### Checkpoint W1-d, `0a51684`, `69f8e41`, `25a7abb`, `76fd180`
- **Scope:**
  - Held-out corpus.
  - Nested comprehension space, tuple-initialised intervals and product rendering.
  - Separate element length and magnitude dimensions.
  - Module-level call summaries with lazily bound argument sizes (D-W1-05).
  - Unresolved free-name callees, and methods on literal or computed receivers, are opaque for space.
- **Defects:** DEF-W1-12 to DEF-W1-18 fixed. Three of them were unsafe space claims: DEF-W1-12, DEF-W1-17 and DEF-W1-18.
- **Tests:** `tests/test_w1_call_summaries.py` has 20 cases; the regression file has 7 more.
- **Backend suite at `76fd180`:** 4466 passed, 0 failed, 123 skipped (RCPT-W1-03).

### Checkpoint W1-e, `4b61a24`, `9916a0f`, `0c0160d`
- **Scope:**
  - **Local sizes are derived, never input dimensions (DEF-W1-19).** A local's bound is its initial value plus every growth site times the trips around it. An alias, a rebinding, an undocumented method, an unknown call, a nested scope or a self-dependent worklist leaves it unknown.
  - **Custom classes (D-W1-07).** A local instance of a plain module class is rewritten into per-attribute locals and method functions. Costs come only from method bodies: a deceptive `take`, `push` or `sort` gets what its body does, and heapq works under arbitrary names. The state is charged to the caller's space.
- **Tests:** `tests/test_w1_local_sizes.py` (11 cases) and `tests/test_w1_class_summaries.py` (15 cases).
- **Backend suite at `9916a0f`:** 4490 passed, 0 failed, 123 skipped (RCPT-W1-06). `0c0160d` adds two test cases only.
- **SEM-04 is only partly met.** An instance passed into a wrapper function, inheritance, constructor arguments and method-to-method calls stay unknown.
- **Observation for I-06:** `in` is costed at the container's size for every kind, while `dict.get` is O(1). The worst-case and expected hashing models need one stated rule.

### Checkpoint W1-f, `11ce970`, `1bb6b55`
- **Scope:**
  - **Call-resolution states (D-W1-08, SEM-06).** Every call edge is RESOLVED_STATIC, POSSIBLE_TARGETS, EXTERNAL or UNRESOLVED, with a reason. The Python and JS/TS extractors now report binding facts (module and local binding counts, dynamic namespaces, class bases). Self/this dispatch lists the method and its overrides as possible targets and is never static.
  - **Fixes:** class scope no longer leaks into methods (DEF-W1-20); JS `this.m()` keeps its receiver (DEF-W1-21); a dispatch site shared by two overrides no longer pairs them (DEF-W1-22). Test evidence links only through static calls.
  - **Wrapper calls (SEM-04).** An instance passed to a module function that only calls its methods is costed through that function. Growth inside a method's or wrapper's loops is multiplied by their trips (DEF-W1-23).
- **Tests:** `tests/test_w1_call_resolution.py` (27 cases) and `tests/test_w1_class_summaries.py` (now 18 cases).
- **Backend suite at `1bb6b55`:** 4522 passed, 0 failed, 123 skipped (RCPT-W1-09). Goldens and held-out output are byte-identical to `9916a0f` (RCPT-W1-10, RCPT-W1-11).
- **Rows moved to PASS (mode U):** SEM-04, SEM-06, I-04, I-05. Their limitations are recorded in the rows.

### Checkpoint W1-g, `31855c9`
- **Scope (D-W1-09):** one versioned flow IR (`samanvaya-flow-ir-v2`) for Python, JavaScript and TypeScript, emitted by the per-language front ends and analysed once in `control_flow.py`.
  - **CFG:** short-circuit conditions become test blocks with true/false edges (DEF-W1-24). JS counting loops, nested blocks and arrow bodies are supported (DEF-W1-25). Unsupported statements stay in the graph with conservative facts and an edge to the exit.
  - **Contract:** the IR is validated before a graph is built, and graph invariants are checked on every analysis (DEF-W1-26). Operation ids are tree paths, so they are stable when unrelated code moves.
  - **Data flow:** reaching definitions with conditional writes and possibly-uninitialised reads; flow-sensitive may points-to that attributes mutation through aliases, containers and element loops (DEF-W1-27). Effects without a documented contract are listed as unknown.
- **Tests:** `tests/test_w1_flow_ir.py` (56 cases), including Python/JS/TS conformance on equal observations.
- **Backend suite at `31855c9`:** 4578 passed, 0 failed, 123 skipped (RCPT-W1-12). Goldens and held-out output are byte-identical to `1bb6b55` (RCPT-W1-13, RCPT-W1-14).
- **Rows moved to PASS (mode U):** SEM-02, SEM-03, I-12.

### Checkpoint W1-h, `086d25e`
- **Scope (SEM-01, I-01):** registry retirement check. No analysis code changed.
  - **Production diff since `b37dead`:** no algorithm-name logic added. A token scan of all production Python and the JS workers finds no algorithm-name identifier. The structural rule registry is pinned to its 12 baseline rules.
  - **Deceptive names:** six same-body pairs (Python, JS, TS) such as a summing `bubble_sort` or a list named `visited` give identical bounds, patterns, hypotheses and flow. The `visited` list is still costed O(n²).
  - **Corpus renaming (`evidence/w1_names/`):** every user identifier in the golden and held-out corpora renamed in place to deceptive algorithm names; 79/79 cases identical after mapping back (343 identifiers).
- **Tests:** `tests/test_w1_name_independence.py` (10 cases).
- **Backend suite at `086d25e`:** 4588 passed, 0 failed, 123 skipped (RCPT-W1-15). Names check RCPT-W1-16; goldens and held-out byte-identical to `31855c9` (RCPT-W1-17).
- **Rows moved to PASS (mode U):** SEM-01, I-01. Limitation: legacy rules stay as display-only annotations; test detection uses naming conventions.

### Checkpoint W1-i, `46c6a21` and `2ba8fa2`
- **Scope (I-06, SEM-08, D-W1-10):** one stated cost model.
  - **Hashing (`46c6a21`):** every operation on a value established as a set or dict (membership, get/setdefault, keyed access and store, add, discard, remove, keyed pop, keys-view membership) costs expected O(1) and lists the hashing assumption. Membership on a sequence or an untyped value is a scan bounded by its size (DEF-W1-28, DEF-W1-29). JS/TS `Set.has` and `Map` lookups follow the same rule through the shared lowering.
  - **Growth (`2ba8fa2`):** list append/extend states the amortized model; keyed stores state the hashing model (DEF-W1-31). Repeated string concatenation in a loop (`s += x`, `s = s + x`) now claims no time or space bound instead of O(n)/O(1) (DEF-W1-30).
  - **Re-derived expectation:** the ordered-unique comprehension over a set in `test_w1_local_sizes.py` is O(n log n), not O(n²): n expected-O(1) set tests, then the sort dominates.
- **Tests:** `tests/test_w1_hashing_model.py` (15 cases), `tests/test_w1_cost_models.py` (13 cases).
- **Backend suite:** 4603 passed at `46c6a21`; 4616 passed, 0 failed, 123 skipped at `2ba8fa2` (RCPT-W1-18). Goldens, held-out and name-independence output are byte-identical (RCPT-W1-19).
- **Rows moved to PASS (mode U):** SEM-08, I-06.

### Checkpoint W1-j, quality worker rebuild at `2ba8fa2`
- **Image:** `samanvaya-quality:closure-2ba8fa2` (`sha256:c4582238450f79d99f3d3091cd660f5bd30cab33aacc0ed1dd89d58803e98086`), built from this branch. `samanvaya-quality:3` is kept unchanged.
- **Sandboxed fixture run (RCPT-W1-20):** same 12-fixture payload and sandbox flags as the `:3` verification. Output is identical to `:3` apart from finding ids, which are random per run.
- **Finding:** the quality worker reports `function_discovery: not_analyzed` in every run, old and new. It copies the discovery package but does not run it. W1 analysis runs in the API process (`static_findings`), so this rebuild cannot verify W1 behaviour live.
- **Live W1 verification needs an API-driven run on a real PR:** blocked by EXT-02 (read-only GitHub token). The disposable stack (`samanvaya-intel-mongo`, `algo-e2e-*`) is stopped since the Docker restart and has not been restarted.

### Checkpoint W1-k, `83935bd`
- **Scope (SEM-05, I-07):** independent cost derivation.
  - **Term provenance:** the derivation names the lines of every non-constant top-level term (`Lines 5-6 contribute O(n)`), and every parameter that introduces no dimension (`Excluded dimension: parameter 'n' ...`) (DEF-W1-34).
  - **Space:** `heapq.heappush` is now a growth site, so a heap of m tasks is O(m) rather than O(1) (DEF-W1-32). Growth of unknown size by `extend`/`update` is unknown, not constant (DEF-W1-33).
  - **Required cases 1-10** of the semantic architecture pass, including test 5 (copy and slice share the source dimension), which the earlier I-07 note left open.
- **Tests:** `tests/test_w1_term_provenance.py` (13 cases).
- **Backend suite at `83935bd`:** 4629 passed, 0 failed, 123 skipped (RCPT-W1-21). Goldens, held-out and names output byte-identical (RCPT-W1-22).
- **Rows moved to PASS (mode U):** SEM-05, I-07.

### Checkpoint W1-l, `5b9552f`
- **Scope (SEM-09, I-14, D-W1-11):** one confidence contract, `complexity.canonical_confidence`.
  - **Values:** confidence is always one of high/medium/low/none on complexity records. A record with no bound is `none` (it was `low`, DEF-W1-35).
  - **Historical JS records:** they keep the retired estimator's documented `medium` default, but a stored null or a non-canonical word is no longer passed through (DEF-W1-36).
  - **History API:** it presents every complexity record of a stored row under the contract without rewriting storage (DEF-W1-37).
  - **Unchanged:** discovery records still carry no confidence (D-W1-02).
- **Tests:** `tests/test_w1_confidence_contract.py` (14 cases, including the index-head BFS in TS and a real-route read of old-format rows).
- **Backend suite at `5b9552f`:** 4643 passed, 0 failed, 123 skipped (RCPT-W1-23). Evidence outputs byte-identical (RCPT-W1-24).
- **Rows moved to PASS (mode U):** SEM-09. I-14 re-verified at `5b9552f`.

### Checkpoint W1-m, `101ed68`
- **Scope (SEM-10, I-13):** frontend CI root cause, reproduced with the `ci/run_tests.sh` command (`npx vitest run --reporter=junit`) on Linux `node:22.14.0-bookworm-slim` after `npm ci`. Dependencies are in a Docker volume, not the worktree.
  - **Before (`7bd715b`):** 513 tests, 0 failures, exit 0. Stderr has `Error: Not implemented: navigation (except hash changes)` from a JSDOM link-click timer (RCPT-W1-25). The historical exit 1 does not reproduce.
  - **Root cause:** the Reports download test let `saveBlob` click a temporary `blob:` download link, which JSDOM cannot navigate. Browsers download normally. The test also never asserted the saved file.
  - **Fix:** the test captures the anchor click and asserts one click, the blob URL, the `delivery_risk_YYYY-MM-DD.csv` name, link removal and URL revocation (DEF-W1-38). No production change.
- **After (`101ed68`, RCPT-W1-26):** Vitest 513/0/0, exit 0, empty stderr. `npm run lint` exits 0 (0 errors, 23 pre-existing warnings). `vite build` exits 0.
- **Rows moved to PASS (mode U):** SEM-10, I-13. Limitation: the historical CI log is unavailable (EXT-02), and a real CI run needs EXT-03.

### Checkpoint W1-n, `97397dc`
- **Scope (SEM-11, I-15):** JUnit uploads.
  - **Finding:** the test-runs API never returns 404 (it answers 401/403/409), so the historical 404 means a wrong URL, most likely a base already ending in `/api`. The upload step was `continue-on-error` and each failure was only echoed, so the run stayed green (DEF-W1-39).
  - **Uploader:** a base ending in `/api` is rejected, and HTTP errors name the endpoint, never the token (DEF-W1-40). The repository and provisioned copies are now one script, kept identical by a test (DEF-W1-41): failed on any failure or a non-zero exit, otherwise passed if anything passed, else skipped. Zero-test reports are refused.
  - **Workflow:** the upload step fails on a failed upload or a missing report. Repositories without secrets still skip. JUnit reports and the manifest are kept as the artifact `junit-reports`.
  - **Pre-existing order-dependent test:** `test_intel_v4_ci_evidence` failed when run after `test_upload_junit_results`, because both import different copies as `upload_junit_results`. It is resolved by the single script.
- **Tests:** `tests/test_w1_junit_upload.py`. It runs the workflow's own upload-step script with bash against a local HTTP server.
- **Backend suite at `97397dc`:** 4667 passed, 0 failed, 123 skipped. Ruff runtime checks are clean (RCPT-W1-27).
- **Status:** SEM-11 and I-15 are **BLOCKED**, not PASS. Their acceptance needs a real Actions run with artifact id and download (EXT-03, EXT-02).

### Checkpoint W1-o, `e6d5ed4`
- **Scope (SEM-07, I-11):** incremental reuse and bounded context.
  - **Finding:** discovery walked files alphabetically, so under the bounds a changed file could be dropped while unrelated context was kept, and nothing said so (DEF-W1-42). The file bound also counted skipped `.md`/`.txt` paths (DEF-W1-43).
  - **Order:** with the changed files given, discovery analyses the requirements file, the changed files, files that import them or that they import, tests, then the rest. Without them the order stays alphabetical.
  - **Coverage:** every report has a `coverage` record: files received, analysed, from cache and skipped by reason; changed files analysed and not analysed; functions retained and dropped; the bounds; the order used.
  - **Reuse:** per-file extraction is reused only for identical bytes under the same `(organization_id, project_id)` and extractor fingerprint (a hash of `discovery/*.py` and `benchmark_worker/*.cjs`, so a parser or library-model change invalidates it). Cross-file call resolution is always recomputed, so callers of a changed file are re-linked. No scope means no reuse; a malformed scope is rejected.
- **Tests:** `tests/test_w1_incremental_discovery.py` (14). A cached base-to-head run equals a clean one; renaming a callee unlinks its byte-identical caller; no reuse across organisations or projects.
- **Backend suite at `e6d5ed4`:** 4681 passed, 0 failed, 123 skipped. Ruff runtime checks are clean. Goldens, held-out and name-independence outputs are unchanged (RCPT-W1-28).
- **Status:** SEM-07 and I-11 **PASS** (mode U). The cache is in-process only; live PR verification stays blocked by EXT-02.

### Checkpoint W1-p, `5be2cfb`
- **Scope:** the six review issues still open (I-02, I-03, I-08, I-09, I-10, I-16) and SEM-12.
  - **I-02 (DEF-W1-44, D-W1-12):** facts named after a method (`.sort`, `.add`, `.pop`, `push`, `filter`...) were recorded for any receiver, so `report.sort()` on an arbitrary object gave an ordering purpose. They now count only when the flow analysis established the receiver's kind and that kind documents the method; otherwise they stay as marked observations. Two tests that encoded name-only inference now use receivers of an established kind, and their original sources are kept as negative cases.
  - **I-03:** CFG, reaching definitions and aliasing were delivered under SEM-02/SEM-03; mapped, with their limits.
  - **I-08:** no change needed. New tests pin that recurrences are derived only from a guarded strict decrease and that ten adversarial shapes (growing, zero or fractional step, another argument, wrong or foreign guard, alias, unshrunk slice, call under a branch, length guard 0) are unknown, in Python and JavaScript.
  - **I-09, I-10:** intent, test evidence and contracts were already separate fields and gates; one new test pins the separation, and the existing contract-gate tests are mapped.
  - **I-16 (DEF-W1-45):** sentinel sources (module bodies, decorators, defaults, annotations, metaclasses, static blocks, IIFEs, dynamic import) never execute through discovery, flow or complexity. The parser subprocess no longer inherits the server's environment.
- **SEM-12:** `evidence/w1_review/issue_evidence_map.md` maps all 16 issues (15 PASS, 1 BLOCKED) with corpus denominators. SEM-12 is **BLOCKED**: the held-out labels came from the implementing agent, so an independent labeller is needed (EXT-03).
- **Backend suite at `5be2cfb`:** 4708 passed, 0 failed, 123 skipped. Ruff runtime checks are clean. Goldens, held-out and name-independence outputs are unchanged (RCPT-W1-29).

### Checkpoint W1-q, `6e74044`
- **Scope:** AL-01..AL-11 and AL2-MATH-01..18 (the golden rows).
  - **Audit (`evidence/w1_al2/run_al2_audit.py`):** for every golden row and language it checks time, space, the stated model and derivation, and that an arbitrary variant (one piece replaced by an opaque call) abstains with a reason. Expectations are transcribed from the rows, not from engine output.
  - **Control:** the same audit at the previous engine fails 9 of 54 records: G-07 (no sorting model), G-08 (O(2^n), not O(phi^n)) and G-17 (no output/auxiliary split), each in Python, JavaScript and TypeScript.
  - **Fixes:** DEF-W1-46 gives tight characteristic-root bases (Fibonacci O(1.619^n); tribonacci O(1.840^n)), with mixed calls labelled not tight. DEF-W1-47 adds `space_breakdown` (output vs auxiliary). DEF-W1-48 states the sorting model. Decision D-W1-13.
  - **Changed test expectations:** four tests asserted O(2^n) for Fibonacci; they now assert the tight O(1.619^n). No check was removed.
  - **AL-01/AL-10:** a new test pins qualified names and exact ranges for methods, nested functions and lambdas/arrows in PY/JS/TS (values counted by hand).
- **Evidence:** audit 54/54 PASS (`al2_6e74044.json`). Golden output changed only in G-08 and held-out output only in H12 (O(3^n) -> O(1.840^n)); verdicts are unchanged, and the new files are `goldens_shared_6e74044.json` and `heldout_6e74044.json`. Names are unchanged.
- **Backend suite at `6e74044`:** 4728 passed, 0 failed, 123 skipped. Ruff runtime checks are clean on backend, ci and evidence (RCPT-W1-31).
- **Status:** AL-01..AL-11 and AL2-MATH-01..18 **PASS** (mode U). The goldens were transcribed by the implementing agent; independent labelling is SEM-12 (EXT-03).

### Checkpoint W1-r, `39d315c`
- **Scope:** the 23 mode-U contract, mode and decision rows: AL-12..AL-17, AL-20 and AL2-CORE-01..16.
  - **Runner (`evidence/w1_core/run_core_rows.py`):** each row names its tests. The runner resolves each name to exactly one file, runs the row with a JUnit report, and fails the row on any missing, failed, errored or skipped test.
  - **Fixes:** DEF-W1-49 converts ms/s and bytes/KiB/MiB exactly at the requirement boundary, with policies kept canonical. DEF-W1-50 adds the non-dominated trade-off set, which never names a winner. Decision D-W1-14.
  - **New tests:** advisory retry routes (CORE-15); oracle, forbidden mutation and Python/Node generator parity (AL-17, CORE-07, CORE-08); scope accounting (CORE-03); Mode A standalone measurement (CORE-05, previously untested).
  - **Retracted:** I first suspected CORE-10 compared milliseconds to seconds. The schemas only ever admitted seconds and bytes, so that was not a bug; the real gap was missing conversion.
- **Controls:** removing the route freshness gate fails 6 retry tests, and removing the post-inference recheck fails 1. The unit tests cannot run against the previous code, which has no conversion and whose schema rejects milliseconds.
- **Evidence:** 23/23 rows PASS with no skips (`core_rows_39d315c.json`). Golden, held-out, name and AL2 hashes are unchanged.
- **Backend suite at `39d315c`:** 4798 passed, 0 failed, 123 skipped. Ruff runtime checks are clean (RCPT-W1-32).
- **Status:** the 23 rows **PASS** in mode U.
  - CORE-05 limitation: with unknown production limits, the task-level label for a single candidate reads CONDITIONAL_COMPARISON.

### Checkpoint W1-s, `18615d6`
- **Scope:** the safety rows AL-21, AL-22 and AL2-SAFE-01..06 (mode S).
  - **Runner (`evidence/w1_safe/run_safe_rows.py`):** uses the same rules as the core runner. It runs with the host Docker socket and refuses to start unless the Docker tests are enabled.
  - **Worker images:** checked byte-identical to the candidate's worker files.
- **New tests:**
  - Injection and privacy: a PR source carries an injection comment and a secret marker, and every model request is captured. Attacker-shaped model answers are rejected.
  - Sandbox probes inside real containers.
  - A seven-role approval and activation matrix, with a source scan for code that turns execution on.
- **Controls:** run outside the sandbox, every probe gives the unsafe answer. The flag scan finds the tests' own overrides.
- **Fix:** DEF-W1-51 corrects the approval refusal message, which named the CEO although the CEO cannot approve. Behaviour is unchanged.
- **Correction to W1-r:** CORE-05 was not "previously untested". `test_approved_new_function_uses_one_candidate_without_comparison` already covered one candidate and completion. The W1-r test adds the decision checks (no winner, eligibility only) and the static-only cases; the core runner now maps both, and the row is re-run at `18615d6`.
- **Evidence:** 8/8 rows PASS with no skips (`safe_rows_18615d6.json`). 212 opt-in Docker tests passed (202 existing plus the 10 new probes). Core rows are 23/23 at `18615d6`.
- **Not run:** the two real-Mongo tests (they need a disposable mongod).
- **Limitation (SAFE-06):** the candidate source stays on the benchmark run after completion. It is excluded from every read.
- **Backend suite at `18615d6`:** 4834 passed, 0 failed, 133 skipped (the skips include the opt-in Docker tests, which ran separately: 212 passed). Ruff runtime checks are clean (RCPT-W1-33).

### Checkpoint W1-t, `59103e4`
- **Scope:** the frontend rows AL2-UI-01..17 and AL2-REG-01 (mode F).
- **Tests:** `w1AlgorithmUiRows.test.jsx` has 27 tests, one or more per row. They render the shipped report, the run page behind its role guard, the workspace and the Code Quality pages, with the API mocked at the adapter.
- **Row runner (`evidence/w1_ui/run_ui_rows.py`):**
  - Runs the whole vitest suite once and maps exact test titles to rows. A missing, failed or skipped test fails its row.
  - Also runs oxlint and the production build.
- **Controls (`run_ui_controls.py`):**
  - 17 source mutations are each caught by every row they name, and the tree is unchanged afterwards.
  - Mutations include: a winner taken from the first candidate, a bypassed role guard, a cache fallback after refusal, raw JSON restored, a section read from a stale render, and a duplicate key.
  - Seven of the new tests also fail on the pre-fix UI.
- **Browser (AL2-UI-14, AL2-UI-16):**
  - The project's Vite dev server ran in the browser pane at 360x780, with `/api` on a local stub that does not check sign-in.
  - Measured 24 report views plus 5 other views for page overflow.
  - Checked focus with real Tab presses, and reload and Back through report → Analyses → History.
  - Every request went to the stub (`browser_stub_requests.jsonl`).
- **Fixes:** DEF-W1-52..60.
  - Separators and raw JSON.
  - Revision labels, and the review action for a blocked benchmark.
  - The compatibility panel moved out of Code Quality.
  - Found in the browser: 360px overflow from long names, the report route without its stylesheets, section and project lost on refresh and Back, and a duplicate sibling key.
- **Evidence:**
  - Rows 16/16 vitest-mapped PASS plus UI-14 from the browser.
  - Frontend 540/540 passed, oxlint at baseline, build OK.
  - Backend: 4834 passed, 133 skipped (the opt-in Docker and real-Mongo tests; 0 failed); Ruff E9/F63/F7/F82 clean; Bandit with the CI blocking flags (-ll -iii, tests excluded) exit 0, no findings.
- **Limitations:**
  - The browser rows used a stub backend, not a live authenticated stack.
  - pip-audit was not run because it needs an external service.
  - The real-Mongo tests are still not run.

### Independent golden run (`evidence/w1_goldens/`)

Sources are written per language for this check. Verdicts compare exponent maps, not strings.

| Run | Python | JavaScript | TypeScript |
|---|---|---|---|
| Baseline b37dead (first harness version; Python without discovery facts) | 13 pass, 4 unknown, 1 wrong (G-13) | 8 pass, 10 unknown | 8 pass, 10 unknown |
| d04db40, legacy JS estimator | 17 pass, 1 unknown | 8 pass, 10 unknown | 8 pass, 10 unknown |
| d04db40, shared engine (production path) | 17 pass, 1 unknown, 0 wrong | 16 pass, 2 unknown, 0 wrong | 16 pass, 2 unknown, 0 wrong |
| ac7969c, 25a7abb, 76fd180, shared engine (identical output, sha256 `e059ab42…`) | **18/18** | **18/18** | **18/18** |

- Abstentions that are the required outcome count as pass: G-12, G-13, G-15, G-16.

### Held-out corpus (`evidence/w1_heldout/`)

The corpus has 25 cases with arbitrary names and novel compositions. Labels were frozen before the first run, corpus sha256 `43a3dc88…`.

The runner judges time bounds against the labels. Space was audited by reading each record.

| Run | Python (20), time verdicts | JavaScript (5), time verdicts | Unsafe underestimates |
|---|---|---|---|
| d1f50be (first run) | 12 correct, 5 abstained (H01, H02, H03, H06, H21), 2 correct abstentions, 1 claimed on UNKNOWN_OK (H22) | 2 correct, 2 abstained, 1 correct abstention | Time: 0. Space: H04 reported O(m + n) for O(m·n) (DEF-W1-12). H01 and H02 claimed O(1) over a callee with no summary (DEF-W1-17) |
| 25a7abb | 15 correct, 2 abstained (H03, H06), 2 correct abstentions, 1 adjudicated (H22, D-W1-06) | 2 correct, 2 abstained (J04, J05), 1 correct abstention | Time: 0. Space: H13 claimed O(1) for `"".join` (DEF-W1-18) |
| 76fd180 | 15 correct, same verdicts as 25a7abb; H13 space now unknown | same as above | 0 time, 0 space |
| 9916a0f | **16 correct**: H03 is now O(n²) \| O(n). 1 abstained (H06), 2 correct abstentions, 1 adjudicated (H22). No other record changed | same as above | **0 time, 0 space** |

Remaining abstentions:
- **H06:** iterating a copy while appending to the original. The parameter's growth isn't modelled, so the space is unknown.
- **J04, J05:** methods on an untyped JavaScript parameter. They're kept deliberately, because the receiver's type isn't established.

### Open in W1 (next actions, in order)
1. **Live W1 verification:** rebuild the API image from the candidate and run Algorithm Intelligence on a real PR in the disposable stack. Blocked by EXT-02 (and EXT-04 for the AI path).
2. **Remaining W1 rows:** R (AL-23, AL-25) and L (AL-18, AL-19, AL-24, AL2-LIVE-01..08; EXT-02/EXT-04 for the live PR and AI paths). SEM-11 and SEM-12 await EXT-03.

## Not started in this checkpoint
- G1: Phase 1 blockers. BASE-06 and CQ-27 need the owner (EXT-01). CQ-50 needs a read-only token on the machine (EXT-02). CQ-48 is local work, still to do.
- G2: W2 to W7.
- G3: Phase 3 (M0 to M4).
- G4: Application-wide (A0 to A7).
- G5: Final gate.
- Matrices: all rows remain NOT_RUN except where a row above says otherwise.

Verdict at this checkpoint: **IMPLEMENTATION_INCOMPLETE**.
