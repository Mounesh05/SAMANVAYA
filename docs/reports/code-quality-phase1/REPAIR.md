# Code Quality Phase 1 repair and acceptance

The repair branch was created from the available local `testing` revision `ea3db1277362d4e6efac94bb433a0b9038f1133f`. The original checkout remained on `testing`. The remote could not be reached through the configured proxy, and the preliminary commit `c94a7491cf78daca0d26b05f55d88aa85e9ba4e7` was absent from the local object store. The earlier phase-gate and application-closure receipts remain historical evidence.

## Defects repaired

| Defect | Cause and repair | Regression evidence |
|---|---|---|
| Coverage format and validation | `integrations/github/test_artifacts.py` recognized only coverage.py JSON and trusted unchecked path identities. It now parses Istanbul line summaries for QA imports, derives results from counts, validates totals and canonical paths, and rejects duplicate JSON keys and normalized path collisions. | Seven new acceptance cases failed against the starting parser. The focused suite exercises both formats, path normalization, aliases, and invalid totals. |
| Coverage attributed to the wrong suite | `domain/services/actions_report_import.py` attached a lone report to unrelated JUnit rows. Evidence now stays with the producing artifact. A report without exactly one associated JUnit document is stored separately from suite coverage. | Mixed report import, removal of a frontend artifact, and a reimport check on disposable MongoDB. |
| Incomplete or misleading aggregate coverage | `domain/services/code_quality_service.py` required one report to cover all selected files. It now assembles disjoint reports within one exact workflow attempt, exposes the component denominators and scope, and keeps partial or ambiguous coverage outside scoring. | Controlled 107/292 mixed-language aggregate, missing frontend coverage without Python fallback, exact-revision and newer-attempt regressions. |
| Base evidence and trust policy | The importer previously accepted only the PR head or confirmed merge commit, and Code Quality relied on release configuration. It now stores base receipts under a distinct source and uses Code Quality workflow pins with a compatibility fallback. Base receipts cannot activate QA or satisfy delivery/PR verification. | Mounted QA import with exact base revision, two identical imports, two MongoDB receipts, and the base excluded from delivery QA. |
| Stale artifacts after a corrected import | An updated provider inventory could leave a previous artifact eligible under the same attempt. The importer rechecks the inventory before storing and marks receipts absent from the replacement inventory inactive. Their IDs and historical data are retained. | Replacement artifact test verifies that the stale report is inactive and the result becomes partial. |
| Nested dependency audit evidence | The isolated JS analyzer treated a package without a root manifest as unauditable. Verified snapshots now use bounded nested manifest discovery, no offline network calls, and validated native npm and pip-audit reports or the normalized advisory format. Separate reports attach only when their manifest digests cover the pinned dependency inputs without overlap. npm versions come from the pinned lockfile. | Controlled Python zero-finding audit and frontend package advisory with exact lockfile version, severity, identity, and direct dependency status. |
| Advisory scoring and presentation | Imported advisory severity was discarded and a missing dependency audit could appear as zero dependency risk. Trusted advisories now contribute to Quality using the security severity weights and to Risk using its existing independent dependency formula. An unmeasured snapshot exposes a null dependency risk dimension while retaining the existing risk formula. | Controlled advisory contributes 2 points to the Quality dimension penalty and 20 points to the Risk dependency dimension before weighting. |
| Contextual diagnostics described as no findings | The interpretation package sent only actionable details and omitted the total and contextual counts. Code Quality now supplies counts and builds the published headline deterministically. An exception at the PR interpretation boundary produces a partial or failed report with a structured AI status. | Context-only prompt-to-advisory test, failed PR adapter test, existing citation and unsupported-claim tests. |
| Coverage and audit status unclear in the interface | The Evidence tab previously displayed only a percentage or a generic unavailable label. It now displays trust gaps, measured scope, component counts and denominator types, missing suites, and dependency advisory details. | Vitest validates the count-weighted 36.64% presentation and existing zero and unavailable states. |

## Evidence configuration

Configure these settings for the Code Quality backend. Leave release settings under their existing release policy. Exact branch names and hexadecimal SHA-256 values are comma-separated where multiple values are required.

| Setting | Value |
|---|---|
| `QUALITY_TRUSTED_WORKFLOW_PATH` | A reviewed workflow path such as `.github/workflows/ci.yml`. |
| `QUALITY_TRUSTED_WORKFLOW_SHA256` | SHA-256 of the workflow file's exact Git blob bytes at each approved revision. Hash the pinned blob before approving a new workflow revision. |
| `QUALITY_TRUSTED_BUILD_REFS` | Exact same-repository push branches allowed to produce evidence. |
| `QUALITY_REQUIRED_TEST_SUITES` | Logical artifact/JUnit path pairs, such as `backend-test-results/pytest-results.xml,frontend-test-results/vitest.xml`. Missing suites are displayed explicitly. |

To calculate a digest without text encoding or newline conversion, run the following in the evidence repository with the exact revision and workflow path.

```powershell
python -c "import hashlib,subprocess,sys; print(hashlib.sha256(subprocess.check_output(['git','show',sys.argv[1]])).hexdigest())" 'REVISION:.github/workflows/ci.yml'
```

Publish coverage as repository-relative `coverage.json` or `coverage-summary.json` alongside JUnit. For the normal path, suffix artifact names with the run ID and attempt. In explicitly configured Code Quality workflows, the logical artifact names listed in the required suite configuration can also identify first-attempt uploads within the verified attempt window. Reimport an existing run after enabling trust to verify its workflow and archive receipts.

Coverage for scoring includes eligible Python, JavaScript and TypeScript application source in the selected scope. Test sources, type declaration files, blank files, build/test configuration and manifests are excluded from the application denominator. Coverage.py statements and Istanbul executable lines retain their own units. The mixed aggregate divides total covered units by total measured units across disjoint files. A subset alone never contributes a full-scope percentage to a score.

Dependency ingestion supports `dependency-advisories.json` in the `samanvaya-dependency-advisories-v1` schema. Native npm audit v2 and pip-audit JSON require a sibling `quality-evidence.json` with an `audit.tool` and a path-to-SHA-256 map in `audit.inputs`. Supported manifests include nested `requirements.txt`, `requirements-dev.txt`, `package.json` and `package-lock.json`. Use the npm lockfile `packages` index so that every vulnerability node maps to a locked package version. A skipped pip dependency leaves that audit incomplete. Lifecycle and alternate manifest formats outside these contracts remain unqualified.

## Verification

| Check | Result |
|---|---|
| Focused backend | 138 passed and 3 skipped with `SAMANVAYA_CQ_REPAIR_MONGO=1`. The skips require authorized hosted TaskFlow evidence or an isolated worker image. |
| Disposable MongoDB | Mounted QA imports used generated organizations and artifacts, a unique ID index, two repeat imports, and database record assertions. |
| Frontend | 522 Vitest tests passed across 70 files using the threads pool and native config loader. Production Vite build passed with the existing Not Found import warning. |
| Full backend | 3,994 passed, 347 failed, 134 skipped and 184 setup errors in a run during implementation. Representative temp-directory and subprocess failures also occurred on unchanged `testing`. Other failures require diagnosis before declaring a clean baseline. |
| TaskFlow PR #5 | Pinned standalone Radon measured maximum complexity 13 to 1, and maintainability 52.11 to 75.30. Lizard confirmed base complexity 13. Oxlint reproduced the unused variable at base line 2 and found no unused variable in the head fixture. This was an independent unused-variable check rather than ESLint parity. |
| TaskFlow PR #7 | Local coverage.py 7.17.0 regeneration at the pinned revisions yielded 79/89 statements to 78/87, fixture 3/4 to 2/2, and 13 passing Python tests on each revision. Radon measured `queue_rank` complexity 2 to 1. These are local results. |
| TaskFlow PR #8 | Exact Git diff confirmed only the workflow YAML changed. Local Python coverage measured 78/87 with 13 passing tests. The controlled mixed-import test replays the expected counts and native artifact structures through the application. GitHub-hosted artifact bytes and frontend counts remain unverified. |
| Standalone analyzers | Ruff 0.6.9, Bandit 1.7.10, mypy 1.11.2, Radon 6.0.1 and Lizard 1.17.10 ran on pinned TaskFlow fixture files. Full pinned worker parity, isolated ESLint/JSX and tsc coverage are open. Click #3902 and p-limit #93 retain their previous partial receipts. |
| Backend lint and security | Blocking Ruff selection `E9,F63,F7,F82` passed. Bandit 1.7.10 passed at `-ll -iii` on changed backend production files. |
| Shared CI and release suites | 12 passed, 1 skipped and 3 uploader fixture setup errors due to Windows temp permissions. |

## Remaining qualification

- Docker Desktop denied access to the Linux engine pipe and the Buildx lock. Rebuild on a host with access using `docker build -t samanvaya-quality:3 -f quality_worker/Dockerfile .` from `backend`. Qualify with the existing worker runner and its enforced isolation and resource limits.
- The local Ollama endpoint timed out and the CLI could not write its log. Controlled AI success, unavailable, retry and validation paths were exercised. Actual inference correlated with this revision remains pending.
- Original hosted TaskFlow artifacts, the remote testing tip and the preliminary parser commit could not be retrieved. The current source, standalone checks, and historical Click and p-limit receipts do not establish a complete real-repository replay.
- Browser acceptance remains pending. The [58-row ledger](../application-closure/tracking/closure_execution_checklist.csv) records exact dispositions and limitations for Phase 1.

**Verdict** The repair candidate contains integrated coverage, trust, dependency and AI fixes. Full backend regression, isolated runtime and analyzer parity, hosted evidence, and final independent acceptance remain open.
