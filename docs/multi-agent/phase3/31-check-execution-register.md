# Phase 3: execution register for the 31 open checks

Run date: 2026-12-04 (IST). Source of the 31 IDs: `SAMANVAYA-Phase3-Pending-Work-ed3532fb.md` (Dec 3 handoff), reconciled 1:1 against [acceptance-status.csv](acceptance-status.csv). There are 31 unique IDs, with no duplicates and none missing.

**MA-24 versus MAS-24.** The 31-check handoff lists **MAS-24** under Phase 2 integration and **MA-24** under Live Ollama. These are two separate ledger rows:

- **MAS-24** covers the integrated SHA and owner acceptance.
- **MA-24** covers failing closed when an external dependency is unavailable.

Neither row is duplicated or dropped.

| Item | Value |
|---|---|
| Repository and branch | `M:\Samanvaya`, `testing` |
| Start HEAD | `2be1c482414f3a03262c57316ffa0a19a8b2911a` |
| Commits made in this run | `ceaba73a` (two new test files), `559f6f09` (register and evidence), `96dd63d0` (MAS-13 approval gate: production code and tests) |
| Phase 3 worktree used for the isolation check | `M:\Samanvaya-MultiAgent` at `5931564c26b4a7205263128f43f49089d4fb388e` (clean; own `.venv`) |
| Disposable storage | `mongod` 8.3.7 on `127.0.0.1:27021` with a scratch dbpath; tests use their own temporary collections |
| Inference guard | Every non-live run set `OLLAMA_BASE_URL=http://127.0.0.1:9`, so no test could reach the live model by accident |
| Evidence files | [evidence/2026-12-04/](evidence/2026-12-04/) |

## Status counts (31 unique IDs)

| Status | Count | IDs |
|---|---:|---|
| PASS | 3 | MA-21, MAS-01, MAS-13 |
| FAIL | 1 | MAS-20 |
| BLOCKED - HUMAN | 18 | MA-33, MAS-24, MA-31, MA-32, MA-35, MAS-05, MAS-19, MA-19, MA-26, MA-22, MA-27, MA-28, MA-29, MAS-17, MAS-18, MA-10, MAS-10, MAS-11 |
| BLOCKED - ENVIRONMENT | 5 | MA-16, MA-17, MA-24, MA-34, MAS-22 |
| IN PROGRESS | 4 | MA-03, MA-07, MA-23, MAS-23 |
| NOT RUN | 0 | |
| NOT APPLICABLE | 0 | |
| **Total** | **31** | |

## Register

**Owner key:** AI = the AI agent, H = a human, Both = the AI agent and a human.

**Implementation key:**

- *Implemented* means production code exists.
- *Partial* means production code exists but a stated element is missing.
- *Defective* means production code exists but a test failed against it.

### A. Phase 2 integration

| Check | Requirement (ledger) | Owner | Dependencies | Implementation | Test status | Verification | Evidence | Blocker | Next action |
|---|---|---|---|---|---|---|---|---|---|
| MA-03 | All relevant evidence and canonical report identity pinned; changed dependency invalidates current publication | AI | Phase 2 reader (`5931564c`) | Implemented | IN PROGRESS | `test_phase2_algorithm_reader.py`; new `test_phase2_phase3_handoff_docker.py` | `evidence/2026-12-04/ceaba73a.log` | None | Durable graph test: a persisted Phase 2 record changes during the job and publication goes stale |
| MA-07 | Algorithm specialist consumes exact verified record; time/space/validation/constraints not fabricated; QA sees applicable findings | AI | Reader; scripted or live specialist | Implemented | IN PROGRESS | A real Docker-executed Phase 2 run, persisted, is read by `PersistedPhase2Reader` and pinned as `ALGORITHM_DECISION` with `algorithm_verified_decision=True` | `ceaba73a.log` (handoff test passed) | None | Run the durable graph's algorithm stage and QA on that persisted record |
| MA-23 | Current authority and exact identity rechecked; no stale or unauthorized current report | AI | Reader | Implemented | IN PROGRESS | Contract revocation on the persisted run withdraws the verified decision on the next read (handoff test) | `ceaba73a.log` | None | Same graph-level race test as MA-03 |
| MAS-22 | Real authoritative fresh Phase 2 result; actual specialist plus QA consumption, no new benchmark execution or AI override | Both | Live model | Implemented | BLOCKED - ENVIRONMENT | Phase 2 to reader half done (MA-07) | `ceaba73a.log` | "Actual specialist" needs live inference; host RAM is below the floor (see MAS-20) | Run with a live model after RAM is freed |
| MAS-23 | Revocation/revision change during graph blocks stale publication; historical output preserved | AI | Reader | Implemented | IN PROGRESS | Read-level revocation verified | `ceaba73a.log` | None | Graph-level mid-run revocation test |
| MAS-24 | Exact integrated SHA, full affected tests and authenticated live workflow; owner acceptance separate | H | Every other row; owner | Implemented | BLOCKED - HUMAN | Focused suite on `ceaba73a`: 216 passed, 4 skipped (live model only). Full backend on `ceaba73a` with disposable MongoDB: **4,740 passed, 129 skipped, 0 failed** (208.66 s) | `ceaba73a.log`, `full.log` | Owner acceptance, authenticated live workflow (accounts) | Owner reviews the integrated SHA once the A, B and E rows close |

### B. Live Ollama

The approved budget is `qwen2.5-coder:3b` only (digest `f72c60cabf62…6225`), at least 25% host RAM free, at most 4 GB GPU, at most 60 minutes, and no Phase 2 model run at the same time. [`tools/budget_monitor.py`](evidence/2026-12-04/tools/budget_monitor.py) enforces the budget. It was checked to pass a normal command and abort one that exceeds the time limit.

| Check | Requirement | Owner | Dependencies | Implementation | Test status | Verification | Evidence | Blocker | Next action |
|---|---|---|---|---|---|---|---|---|---|
| MA-16 | Real typed responses recorded with model/digest, latency and evidence identity; no mock receipt | AI | Budget (approved), host headroom | Implemented | BLOCKED - ENVIRONMENT | `SAMANVAYA_PR_LIVE_MODEL=qwen2.5-coder:3b pytest tests/test_pr_workflow_durability_mongo.py -k actual_ollama` under the monitor | `live1.log`, `live1-resources.json` | Run aborted after 8.2 s: free RAM fell from 27.2% to 20.0% before the model loaded | Re-run after the H-1 action |
| MA-17 | Explicit failure/partial state, bounded handling, preserved evidence; no fake completed report | AI | As MA-16 | Implemented | BLOCKED - ENVIRONMENT | Same run | Same | Same | Same; also an outage test against an isolated second `ollama serve` that gets stopped |
| MA-24 | Fail closed with typed status and bounded retries; no evidence loss or leaked errors | AI | Isolated dependency outage | Implemented | BLOCKED - ENVIRONMENT | Not reached | None | Same as MA-16 | Stop the isolated Ollama or disposable mongod mid-job, then restart |
| MA-33 | ≥30 counterbalanced pairs per language; warm/cold p95, attempt budget, actual call/token overhead, raw timings; required gate met | H | A protocol-sized budget and a pre-declared gate | Implemented | BLOCKED - HUMAN | Not run | None | About 180 graph runs do not fit a 60-minute budget, and the pass gate is not declared in the repository | Owner approves a larger window or a pre-run protocol change, and states the gate |
| MA-34 | Measured resource use within approved budget; missing budget or measurement BLOCKED | AI | Budget (approved) | Implemented | BLOCKED - ENVIRONMENT | Monitor sampled CPU, RAM, Ollama RSS and VRAM | `live1-resources.json` (peaks: CPU 32.8%, Ollama 64 MiB, VRAM 4 MiB; aborted) | No run completed | Re-run after H-1 |
| MAS-20 | 25% free RAM preflight and approved budget; no interference with Phase 2 | Both | Host | Monitor enforces the preflight and floor | **FAIL** | Preflight 27.2% passed; floor breached at 20.0% during the run | `live1-resources.json` | The shared host cannot keep 25% free with the current desktop load (Edge and Chrome together use about 2.8 GB) | H-1, then re-run |

### C. Independent reviewers

The AI agent prepared [reviewer-evaluation-protocol.md](reviewer-evaluation-protocol.md). No reviewer result exists, and none was fabricated.

| Check | Requirement | Owner | Test status | Blocker | Next action |
|---|---|---|---|---|---|
| MA-31 | Predeclared labels, FP/FN/unknown counts, no unsupported promotions; independent adjudication | H | BLOCKED - HUMAN | No independent reviewer or held-out labeled corpus | H-4 |
| MA-32 | Original pilot gates or owner-approved replacement met; denominators and equal evidence disclosed | H | BLOCKED - HUMAN | Reviewers and live inference | H-4, then H-1 |
| MA-35 | Pinned source and CI scope, node trace, independent claim adjudication | H | BLOCKED - HUMAN | Authorized historical PR comparison corpus | H-4 |
| MAS-05 | Wrong symbol, repeated line, copied prompt and unsupported fix withheld or proposed; no guarantee from citation | H | BLOCKED - HUMAN | Independent symbol and fix adjudication | H-4 |
| MAS-19 | Reviewers label technical correctness separately from grounding; raw and accepted metrics | H | BLOCKED - HUMAN | Reviewers | H-4 |

For all five rows, the implementation is in place and the evidence is the scripted evaluation already recorded in the [evidence index](evidence-index.md).

### D. Signed GitHub pilot

| Check | Requirement | Owner | Test status | Verification so far | Blocker | Next action |
|---|---|---|---|---|---|---|
| MA-19 | One canonical job per permitted identity; history and status consistent; no duplicate publication | H | BLOCKED - HUMAN | Signed HMAC intake and deduplication pass with controlled deliveries (`test_pr_workflow_api.py`, included in `ceaba73a.log`) | Pilot repository, read-only App, webhook secret | H-3 |
| MA-26 | Real scoped event, PR and job IDs; duplicate or stale event denied or deduplicated | H | BLOCKED - HUMAN | Not run live | Same | H-3 |

### E. Authenticated browser

| Check | Requirement | Owner | Test status | Blocker | Next action |
|---|---|---|---|---|---|
| MA-22 | Only a permitted actor cancels; late result rejected; UI consistent | Both | BLOCKED - HUMAN | Accounts; also live in-flight inference (H-1) | H-2 |
| MA-27 | Revision, outcomes, applicability, contradictions, evidence, failure and history match API/DB | H | BLOCKED - HUMAN | Accounts and owner review | H-2 |
| MA-28 | UI and backend enforce current permissions; no cached cross-user report | H | BLOCKED - HUMAN | Enabled, denied and second-tenant accounts | H-2 |
| MA-29 | Readable report; explicit loading/error/partial states; correlated sanitized metrics and logs | H | BLOCKED - HUMAN | Accounts; a physical keyboard and mobile check | H-2 |
| MAS-17 | New authorized workflow via API, poll and stored report correlate; unauthorized reads denied | H | BLOCKED - HUMAN | Accounts | H-2 |
| MAS-18 | Superseded report shown as historical; cache invalidated on user/project switch | H | BLOCKED - HUMAN | Accounts | H-2 |

### F. Real release, security and QA evidence

| Check | Requirement | Owner | Test status | Blocker | Next action |
|---|---|---|---|---|---|
| MA-10 | Advisory explains facts and blockers; no agent approval, gate override or deployment | H | BLOCKED - HUMAN | An authorized real release/QA case (no deployment needed) | H-5 |
| MAS-10 | Verified scanner issue and actual advisory interpreted with exposure/reachability distinction | H | BLOCKED - HUMAN | Real verified scanner finding | H-5 |
| MAS-11 | Independent test evidence; proposed tests labeled not executed | H | BLOCKED - HUMAN | Real CI run and independent QA adjudication | H-5 |

### G. Local recovery

| Check | Requirement | Owner | Dependencies | Implementation | Test status | Verification | Evidence | Known limitation |
|---|---|---|---|---|---|---|---|---|
| MA-21 | Lease/fence ownership correct, completed steps preserved, bounded recovery; no duplicate final publication | AI | Disposable MongoDB | Implemented | **PASS** | `test_real_mongo_process_exit_at_each_optional_stage_recovers_once` (8 cases), plus the existing Code-step before/after exits | `ceaba73a.log` | See below |
| MAS-01 | Separate worktree, DB, ports, images, deps and SHA; no Phase 2 writes or production config | AI | Docker, disposable MongoDB | Implemented | **PASS** | Run from `M:\Samanvaya-MultiAgent` at `5931564c` | `mas01b.start`, `mas01b.log` | See below |

**MA-21 verification.** A separate process exits with `os._exit(23)` before and after each optional stage on a job where all six stages apply: security, algorithm, CI and release. After lease expiry, a restarted service:

- runs only the stages that had not finished;
- reaches generation 2;
- stores six steps in order;
- publishes exactly one report;
- returns the same report when it runs a second time.

The existing Code-step tests already cover exits right after the claim and after the Code checkpoint.

**MA-21 limitations.**

- The stage replies are scripted. A real-model interruption is not covered here; see MA-22.
- An exit before the claim leaves no lease to recover. No dedicated crash test covers that boundary.

**MAS-01 verification.** The run used:

- its own `.venv`;
- Phase 3 worker images built from that SHA's source under separate tags (`samanvaya-benchmark-{python,node}:phase3-5931564c`), with a test-only plugin pointing `runner.IMAGES` at them;
- the disposable MongoDB on 27021.

Result: Docker, reader, real-Mongo and restart suites: **29 passed, 4 skipped** (live model only). The shared `:1` images Phase 2 uses were not rebuilt. The worktree stayed clean.

**MAS-01 limitations.**

- No API or frontend ports were opened in this run. Port isolation (8001/5174/27020) comes from the earlier recorded smoke run.

### H. Policy

**Owner decision (2026-12-04).** Attaching a finalized Phase 3 advisory report as evidence to a release candidate is the one approval-gated Phase 3 action. The eligible reviewer is a project-scoped Release Approver.

In code, a Release Approver is an active, same-organization user who:
- has access to the project;
- holds an existing release authority: `release_management.can_manage` (DEVOPS with `RECORD_RELEASE_DECISION`) or `can_verify` (QA with `SIGN_OFF_WORK`);
- is not the requester.

No new role was invented.

| Check | Requirement | Owner | Implementation | Test status | Verification | Evidence |
|---|---|---|---|---|---|---|
| MAS-13 | Real Mongo same job resumes once; exact approval/evidence identity; reject self/expired/revoked/stale | AI (policy: H, decided) | Implemented in `96dd63d0` | **PASS** | 8 tests (listed below) | `mas13.log` (30 passed, 1 skipped, at `96dd63d0`); full backend `full2.log` |

**Implementation boundary**
- **Request.** `POST /api/ai/workflows/v1/jobs/{job_id}/release-attachments` creates a durable record in `pr_report_release_attachments` (PENDING_APPROVAL) and an approval of kind `pr_report_release_attachment` through the existing `hitl_workflow_service`.
- **Binding.** The record is bound to project, organization, release ID, revision and manifest digest, job, report SHA-256, snapshot ID, repository, PR number and head SHA.
- **Request preconditions.** The job must be FINALIZED with a CURRENT report, and the release revision must include that PR head.
- **Approval.** `POST /api/approvals/{id}/approve` re-checks eligibility, claims the approval atomically, and moves the record to APPROVED. The PR workflow worker (`resume_ready`, called from the runtime loop) then re-checks the report, the release revision, the requester's and approver's authority, and attaches the record exactly once. If anything changed, it marks the record STALE and marks the approval failed.
- **Rejection and expiry.** Both settle the record without attaching.
- **Release side.** The release detail lists attached reports under `advisory_reports` with `authority: ADVISORY_ONLY`. Release state, blockers, eligibility, QA verification and deployment approval do not read them.
- **Not done.** No GitHub write integration. Pilot permissions are unchanged.

**Tests (`backend/tests/test_pr_report_release_attachment.py`)**
- exact-identity binding;
- replayed request returns the same record;
- approve, then attach exactly once across repeated resumes;
- replayed approval rejected;
- requester or ineligible user (no project access) rejected;
- rejection never attaches;
- expiry never attaches;
- release revised after approval leads to STALE;
- approver deactivated after approval leads to STALE;
- unrelated release refused;
- unfinished job refused;
- real MongoDB restart: approval recorded, process stops, a new service instance resumes and attaches once, and a second resume changes nothing.

**Known limitations**
- In the real-MongoDB test, the paused attachment record is on real MongoDB, while the approvals and job collections are the test's in-memory database.
- There is no frontend control for the request yet; it is API only.

## Human action list

| ID | Exact action | Why | Blocks | Meanwhile, the AI agent can |
|---|---|---|---|---|
| H-1 | Free host memory for the live window, for example by closing Edge and Chrome (about 2.8 GB), so free RAM stays ≥ 25% with the test process running | The approved floor was breached before the model loaded | MA-16, MA-17, MA-24, MA-34, MAS-20, MAS-22, MA-22 (live part) | Finish the IN PROGRESS graph-level tests |
| H-2 | Provide or authorize synthetic accounts: enabled, denied, and separate-tenant, in the isolated frontend | Browser authorization and cache isolation need real sessions | MA-22, MA-27, MA-28, MA-29, MAS-17, MAS-18, MAS-24 | Write the browser scenarios |
| H-3 | Choose the pilot repository and active pilot owner; install a read-only GitHub App; set the webhook HMAC secret in the approved secret store; map `PR_MULTI_AGENT_AUTO_PROJECT_ACTORS` (`PR_MULTI_AGENT_AUTO_ENABLED` stays false) | A live signed delivery cannot be simulated | MA-19, MA-26 | Nothing further without a delivery |
| H-4 | Name one or more independent reviewers and approve the held-out corpus in [reviewer-evaluation-protocol.md](reviewer-evaluation-protocol.md) | Independent judgment cannot be produced by the AI agent | MA-31, MA-32, MA-35, MAS-05, MAS-19 | Assemble candidate cases for approval |
| H-5 | Provide an authorized real release/QA case, a real verified scanner finding, and a real CI run | Synthetic evidence is excluded by the acceptance text | MA-10, MAS-10, MAS-11 | None |
| H-7 | Approve a latency window large enough for at least 30 pairs per language (about 180 runs), or approve a protocol change before the run, and state the pass gate | It does not fit the approved 60 minutes | MA-33 | None |
| H-8 | Owner acceptance of the integrated SHA once the other rows close | Owner acceptance must stay separate | MAS-24 | None |

## Defect report

No production defect was confirmed in this run.

**Environment and setup issues (not product defects):**

- `test_approval_outbox_survives_database_restart_and_dispatch_race` fails unless `SAMANVAYA_TEST_MONGOD` names a `mongod` binary. With it set, the test passes (`groupA-restart.log`).
- The first monitor launch used a relative interpreter path that `Popen` could not resolve. It was re-run with an absolute path.

## Changed files and commits

- `ceaba73a`: `backend/tests/test_pr_workflow_durability_mongo.py` (MA-21 crash test) and `backend/tests/test_phase2_phase3_handoff_docker.py` (Phase 2 to reader handoff).
- `559f6f09`: this register, the evidence files, the reviewer protocol, and the MA-21, MAS-01 and MAS-20 rows in [acceptance-status.csv](acceptance-status.csv).
- `96dd63d0`: MAS-13. It adds `backend/domain/services/pr_report_release_attachment.py` and `backend/tests/test_pr_report_release_attachment.py`, and changes `backend/api/routes/approvals.py`, `backend/api/routes/pr_workflows.py`, `backend/domain/services/pr_workflow_runtime.py` and `backend/domain/services/release_management.py` (indexes, `advisory_reports`).
- **Full backend regression with MAS-13:** 4,748 passed, 129 skipped, 0 failed (`full2.log`).

## Remaining risks

- The Phase 2 run in the handoff test persists through the test's mock database. The real-Mongo reader path is not yet exercised end to end.
- All live-model rows depend on host headroom. VS Code alone uses about 3 GB.
- MA-21 and MAS-01 pass on scripted stage replies and a source SHA one commit behind `testing`. Neither proves live-model behavior.
