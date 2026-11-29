# Persistent execution ledger — SAMANVAYA application closure

Expected baseline: `b37deadf6364d4b72e400aaedcdc414726d7567c`
Actual baseline: `b37deadf6364d4b72e400aaedcdc414726d7567c` (origin/testing at audit)
Branch / worktree: `feature/application-closure`, local only, created from audited origin/testing. Not pushed.
Specification: `SAMANVAYA_Complete_Application_Closure.zip` (tracking copied to `tracking/` here; originals unchanged).

## Isolation manifest (current session)
| Component | Identity |
|---|---|
| Docker | 29.10.1 (sandbox dockerd, vfs storage) |
| MongoDB | `mongo:7`, mongod v7.0.48, image `sha256:41e8195b2791692695e1dc9bd21cd51d0a3af05fff8ace9304a5c1acf94f1ae1`, disposable DBs `samanvaya_cq48*` dropped after each run |
| Ollama | 0.40.19, image `sha256:7e8c7ba387b11b09dcce1eff1118b1ab433564ed263434a7730c209f2ee346f4`; model `llama3.2:latest` id `a80c4f17acd5` (2.0 GB) = configured `OLLAMA_MODEL` |
| Quality worker | `samanvaya-quality:3` rebuilt from `backend/quality_worker/Dockerfile` at b37dead: `sha256:c8a37e1c937584a435b17b7155191f2a7d0ea8992eb146d042a136406bec54fd`. Historical report prefix `af82a219f1d4…` differs; the build is not bit-reproducible (layer timestamps), so tool pins in `requirements.txt`/Dockerfile are the identity of record |
| Python | 3.12.15, venv from `backend/requirements.txt` |
| Node | frontend `npm ci` from lockfile |
| GitHub | anonymous public HTTPS reads only; no token; no remote writes |
| Feature flags | repository defaults; no production flag touched |

## Gate table
| Gate | Work | Implementation | Verification | Exact SHA/evidence | Next action |
|---|---|---|---|---|---|
| G0 | Baseline inventory | Done | BASE-01 PASS (audit) | EVD-AC-001 | Re-confirm at final candidate |
| G1 | Phase 1 closure | DEF-AC-001 fixed (CQ-48 root cause) | CQ-48 BLOCKED (EXT-05); BASE-06, CQ-27 BLOCKED (EXT-01); CQ-50 BLOCKED (EXT-02); other 54 rows NOT_RUN at new candidate | EVD-AC-002 | Revalidate the 54 rows at candidate; held-out analyzer cases; ESLint parity |
| G2/W0–W7 | Phase 2 closure | Not started this session | NOT_RUN | | Read definitive_phase2 spec; audit against 133 rows + 16 issues |
| G3/M0–M4 | Phase 3 | Not started | NOT_RUN | | |
| G4/A0–A7 | Application-wide | Not started | NOT_RUN | | |
| G5 | Final gate | Pending | NOT_RUN | | |

## Checkpoint 1 — G0 + G1 package 1 (2026-11-28)
- **Baseline (G0):** `git fetch --unshallow`; `origin/testing`=`b37dead`; `feature/algorithm-intelligence-v2`=`d4fca22`; `fix/algorithm-v2-tests`=`b37dead`. `merge-base --is-ancestor` exit 0 for `b37dead`, `8b56018` and `c5ed702`. All three trees are `55c7b4b4ef82285948777e8d2bbedde461d8e8c4`. No remote closure branch exists (`feature/algorithm-intelligence-closure` absent), so there is no competing work to resume.
- **DEF-AC-001 (CQ-48), independently reproduced:** `store_findings` sliced `findings[:500]` in analyzer order, and both callers wrote `findings_count=min(500,n)`. A 100-file synthetic repository at the approved snapshot maximum produced 620 real findings; 120 would have been dropped silently, criticals included if they came late, and the API/UI showed 500 as the total. **Fix:** the shared helper now sorts by the same priority the findings API pages in, stores at most `FINDINGS_STORAGE_LIMIT` (500, unchanged resource bound), and returns `findings_detected/findings_count/findings_truncated`. The run, `GET /runs/{id}/findings` (`detected_total`, `truncated`) and the run page (`role="note"`) all disclose truncation. Scores still use every detected finding.
- **Tests:** red then green, `tests/test_ac_findings_completeness.py` (5 new). Code-quality backend subset: 144 passed. Frontend full: 515 passed / 70 files (historical 513, plus 2 new truncation tests). Full backend suite: see checkpoint 1b.
- **CQ-48 measurement:** `scripts/cq48_scale_benchmark.py`, seed 4848, 3 repeats, tiers of 10/50/100 files, using the real worker image, real MongoDB and the real findings route, compared with an independent oracle from the generator manifest. All oracle and pagination checks hold (see EVD-AC-002). **Blocked:** this host cannot apply worker cgroup limits (`cannot enter cgroupv2 "/sys/fs/cgroup/docker" … threaded mode`; enabling `+memory` returns `Operation not supported`). The receipt was produced in a labelled supplementary mode that strips only the 4 cgroup flags in the benchmark script. Product isolation is unchanged (DEC-AC-001). CQ-48 stays BLOCKED, not PASS.
- **Observation (DEC-AC-002, owner):** Ruff `F*` codes, including F401, map to HIGH severity. This is an existing scoring-affecting policy and was left unchanged.
- **Observation:** a snapshot over 100 files is rejected with the generic message "A pinned server-resolved repository snapshot is required". Public routes reject earlier with explicit messages (422 for more than 100 paths, `is_truncated` for repository scope), so this is internal only. To be reviewed in the APP error-surface rows.
- **Owner actions required:** EXT-01 (credential rotation confirmation and replay authorization), EXT-02 (read-only GitHub token for Click #3902), EXT-05 (a host with a delegated cgroup v2 memory controller), plus the existing EXT-03 and EXT-04.
- **Invalidation:** none of the prior historical receipts are reused as current evidence. All 54 historical Phase 1 passes must be re-run at the final candidate.
- **Committed:** `daeeb29` (local `feature/application-closure`, clean worktree, not pushed).

## Checkpoint 1b — full backend suite attempt (2026-11-28)
- `pytest -q tests` (serial; pytest-xdist is not installed). 4489 collected = historical 4361 pass + 123 skip, plus 5 new. 352 passed and 0 failed before the run stalled at `tests/test_algorithm_benchmark_api.py::test_engineering_roles_can_submit[*]` at about 1 test per minute. The cause is the same host limitation as EXT-05: those paths drive the Docker benchmark runner, whose cgroup limits cannot be applied here. The run was cancelled as **INCOMPLETE**, not counted as a pass. The DEF-AC-001 change does not touch the benchmark path.
- Next: run the suite with the benchmark-runner tests on a capable host (EXT-05), or run the remaining files here excluding only those blocked by EXT-05, listing every exclusion.

- **Next exact action:** then revalidate the remaining Phase 1 rows that can run here (real Ollama is now available for the CQ-28/29/30 AI rows), then begin G2 by reading `definitive_phase2/` in full.

## Windows recovery and severity calibration

Restored original checkpoint, compared export by blob, verified all specification manifests, fixed DEC-AC-002, and independently ran the MongoDB restart and findings regressions. See HANDOVER.md and evidence/recovery.md.

## Cross-language recovery checkpoint

Preserved the recovered semantic implementation, its discovery and PR integrations, and Windows CQ-48 measurement. See HANDOVER.md for current tests and remaining qualification.

## Frozen source eab1937bc9fb2fec6addc2cf57b9e889963dd724

Backend 4427 passed and 123 skipped. Focused semantic 178 passed. Docker benchmark 31 passed. Real MongoDB 5 passed. CQ-48 PASS under enforced limits, receipt EVD-AC-003. See HANDOVER.md for browser and model verification blockers.

## Continuation checkpoint

Source revision c3f2fead73e90bb18601fafef36321247738daff adds the CI/CD specialist to durable PR analysis. It uses the shared artifact provenance validator and requires organization, PR head, run and attempt linkage. The status API and report disclose the applicable stage and the reason it is absent. The specialist receives CI observations and scoped QA claims. The deterministic release gate remains authoritative.

The exact-source targeted backend run returned 68 passed and 1 skipped. The two-file frontend run returned 20 passed with four workers. The original four-worker full-suite instability remains unexplained. EVD-AC-004 and EVD-AC-005 record commands and log hashes.

EXT-04 is now authorized under the updated owner policy. The local model qwen2.5-coder:3b responded twice to a synthetic prompt in 19.3 and 5.0 seconds. Both responses used 670 prompt tokens and generated 151 and 120 tokens respectively. EVD-AC-006 measures an actual endpoint, while paired quality, resource and latency acceptance remains open.

The diff from eab1937b to the starting checkpoint 85102fd8 contains reports only. Existing evidence remains applicable to its recorded source. Rerun affected workflows when qualifying the release candidate. Outstanding work includes verified Algorithm and DevOps handoffs, full CI/CD applicability and live model evaluation, architecture closure, full cross-subsystem browser journeys, and the final release qualification. EXT-01 and live rehearsal under EXT-03 remain restricted.

### Browser, live model and compatibility evidence

At 11b9e120aa3321acbfaad665b7efa1af6362906c, Playwright Chromium completed real Developer login, bad-password rejection, protected-route and account API checks, and session refresh against a disposable local instance. See EVD-AC-010 and the vertical journey register. The native automation pipe still fails. The cached browser fallback did not require installing a package.

The local CI/CD adapter produced two deterministically supported structured claims in 71.97 seconds. This was a direct provider call with synthetic evidence. It exceeded the default 30-second durable specialist stage timeout, and it did not run the complete paired evaluation. See EVD-AC-009. The full four-worker frontend suite passed all 515 tests. The original failures did not reproduce and the JSDOM navigation diagnostic remained. The opt-in real MongoDB suite passed 34 tests.

Source 7c1fc861db2318e7ee05c1b0d63947e221ef1664 adds the mounted history API confidence compatibility fix and backwards-compatible PR workflow progress projection. The semantic and PR history suite passed 70 tests. The cancellation compatibility and applicable CI/CD cases passed three tests. The all-opt-in backend run began before these fixes and reported the cancellation regression, which was then reproduced by test identity and corrected. A frozen candidate run remains necessary.

## Implementation-first Code Quality checkpoint

Source 8489261da5a77847406a04d9cb61087f03d86d0c adds requester-only cancellation for manual Code Quality runs and renders it in the run detail. Expired, cancelled and deadline-ended claims cannot publish. Retry verifies current authority after inference and discards model output if access changed. Baseline metrics are applied only after a successful fenced write. A MongoDB unique slot now makes per-organization admission atomic across workers. The held slot is released by completion, cancellation, failure or recovery.

The targeted Code Quality package passed 115 backend tests. The cancellation screen passed 11 tests. Eight independent MongoDB clients attempting admission against capacity two produced exactly two admissions. EVD-AC-016 through EVD-AC-018 identify the receipts.

The actual Click #3902 comparison used exact recorded SHAs, the rebuilt isolated worker and configured Ollama. It detected 11 base and 10 head findings. Both sides had score 96 with partial evidence. The comparison withheld the delta and recorded completed AI interpretation. Coverage, offline advisory data and snapshot context remained incomplete, and independent tool parity and p-limit were outside this run. CQ-50 remains open.

The earlier all-opt-in backend run finished with 4551 passed, one failed and zero skipped. The only failure was the now-fixed legacy progress projection. Full frontend regression reached 515 passed after the JSDOM test fix, prior to the cancellation UI changes. No full suite has been claimed for the new source. The implementation inventory records partial subsystem coverage and the remaining source and verification gaps. The owner-directed order is Phase 1 implementation, then semantic and workflow completion, then qualification on a frozen candidate. EXT-01 and the external rehearsal portion of EXT-03 remain restricted.

## Continuation on 2026-11-29

Phase 1 now records absent or non-regular selected source in verified Git trees and reports partial composite status when either PR revision is only partly measured. The real p-limit #93 rerun recorded complete AI interpretation and a partial report. Like-for-like measured score delta 0 remains covered by the existing comparison policy. Standalone Ruff and ESLint matched the isolated worker on four held-out positive and clean fixtures. The historical PR analyzer parity matrix remains open. The 114-test lifecycle log and 115-test queue-inclusive log are separate executions at the preceding checkpoint.

The semantic source at 67edfd234efafebc002f5d3d33ab2eebb28d0428 preserves branch-dependent collection aliases and withholds finite time, auxiliary, and output bounds on unsupported self-mutating loops. Targeted semantic regression: 106 passed. The remaining cost and workflow requirements and architectural review issues remain open.

The durable PR graph at 206757afe6bc1acd297f8b4964d043a62aa6e0bc uses approved Algorithm decisions before QA and authoritative release evidence for DevOps. The evidence is scoped by current authorization, its fingerprint is checked before execution and publication, and current task lookups at 920021d4e0382a8a7fde2f30de953a685ce83350 exclude stale results while preserving history. The default specialist stage budget is 105 seconds and provider timeout remains 120 seconds. The total durable attempt budget covers five stages, and heartbeat renewal starts on claim under the existing 90-second lease. The real configured Ollama graph finalized Code, QA and CI/CD in 65.38 seconds on MongoDB in one attempt. Synthetic GitHub evidence was used. Paired, live Algorithm and live DevOps evaluation remain open.

Controlled mounted release tests confirm that exact multi-PR approval allows the gate, changed QA invalidates the result, and gate approval does not establish deployment. No external pilot was used. Final frozen-candidate regression and acceptance closure remain mandatory. Verdict: IMPLEMENTATION_INCOMPLETE.
