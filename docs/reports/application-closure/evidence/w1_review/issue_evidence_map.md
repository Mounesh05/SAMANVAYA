# Review issue to evidence map (SEM-12), `5be2cfb`

Generated from `tracking/review_issue_closure.csv` and the held-out run at this commit. Status: 1 BLOCKED, 15 PASS of 16.

| Issue | Area | Issue | Status | Mapped checks | Evidence | Remaining limitations |
|---|---|---|---|---|---|---|
| I-01 | rules.py | Finite algorithm-specific pattern registry | PASS | SEM-01 | backend/tests/test_w1_name_independence.py; docs/reports/application-closure/evidence/w1_names | The 12 legacy structural rules remain as display-only annotations (pinned, cannot grow); classification uses test-name conventions (test_*, *.test.*) to tell tests from code, which never gates costing |
| I-02 | python_extractor.py | Method-name/syntax-specific facts | PASS | SEM-02; SEM-03 | backend/tests/test_function_discovery.py; backend/tests/test_w1_flow_ir.py | Receiver kinds come from literals, documented library results and annotations; annotations are trusted for kind. JavaScript callbacks are outside the flow IR, so such statements give no method-based purpose |
| I-03 | Static analysis | AST observations do not establish runtime semantics | PASS | SEM-02; SEM-03 | backend/tests/test_w1_flow_ir.py; backend/tests/test_w1_non_executing_extraction.py; RCPT-W1-12 | Normal synchronous flow only: exceptions inside calls are not edges; element contents merge into one location; mutable parameters may alias. Static results are not runtime proof |
| I-04 | Call graph | Lexical candidate resolution is not runtime resolution | PASS | SEM-06; AL-09 | backend/tests/test_w1_call_resolution.py; RCPT-W1-09 | Static analysis only; dispatch targets are candidates, not runtime proof |
| I-05 | Custom data structures | Custom methods not understood from implementation generically | PASS | SEM-04 | backend/tests/test_w1_class_summaries.py; docs/reports/application-closure/evidence/w1_heldout/heldout_1bb6b55.json | Inheritance, constructor arguments and method-to-method calls stay unknown |
| I-06 | Complexity | Incomplete loop, recursion, amortized and library-cost reasoning | PASS | SEM-08 | backend/tests/test_w1_hashing_model.py; backend/tests/test_w1_cost_models.py | Expected-case hashing (stated; worst case linear); amortized growth inferred only for list append/extend; a generator stored and consumed later abstains; repeated string concatenation abstains. AL-05..AL-07 golden rows are verified in the AL batch |
| I-07 | Complexity | Unnecessary n term in two observed complexity outputs | PASS | SEM-05; AL-03; AL-04 | backend/tests/test_w1_term_provenance.py; docs/reports/application-closure/evidence/w1_goldens | Provenance is per top-level statement (a loop's whole term is attributed to the loop's lines); a derived size shares a dimension only for copies, slices and other proven relations. The two historical CI strings were not reproduced: current code already used one dimension for them |
| I-08 | Recursion | Potentially overconfident decrease classification | PASS | AL-07; AL2-MATH-08; AL2-MATH-09; AL2-MATH-10 | backend/tests/test_w1_recursion_evidence.py | Multi-call recurrences are bounded by a^n with depth n (sound, not tight: Fibonacci reports O(2^n), not Theta(phi^n)). Only one-parameter integer and half-slice shapes are supported |
| I-09 | Contracts | Purpose inference is not correctness verification | PASS | AL-13; AL2-CORE-09 | backend/tests/test_w1_intent_contract_separation.py; backend/tests/test_function_discovery.py::test_context_links_callers_and_static_test_expectations_without_verification; backend/tests/test_pr_algorithm_intelligence.py::test_unapproved_or_candidate_controlled_contract_cannot_trigger_execution | Mode U. The approval flow itself is covered by the AL/AL2 contract rows |
| I-10 | Benchmarking | Discovery does not automatically make functions benchmarkable | PASS | AL-12; AL-13; AL2-CORE-08 | backend/tests/test_pr_algorithm_intelligence.py::test_missing_contract_preserves_static_findings_without_execution; backend/tests/test_pr_algorithm_intelligence.py::test_unapproved_or_candidate_controlled_contract_cannot_trigger_execution; backend/tests/test_pr_algorithm_intelligence.py::test_ai_draft_is_not_approval_or_execution; backend/tests/test_pr_algorithm_intelligence.py::test_unsupported_contract_validator_is_unverified_without_execution | Mode U. The safe harness itself (sandbox limits, no network) is AL-18 / AL2-LIVE-01 / AL2-SAFE-03, not run |
| I-11 | Repository scale | Fixed file/source/function/report bounds can truncate context | PASS | SEM-07 | backend/tests/test_w1_incremental_discovery.py | Mode U only. The reuse cache is in-process memory (512 entries, per worker); it is not persisted or shared between workers. Live PR verification needs an API-driven run (EXT-02). Dependency ranking reads import lines, not a resolved module graph |
| I-12 | Languages | No sufficiently enforced common semantic representation | PASS | AL-10; SEM-02; SEM-03 | backend/tests/test_w1_flow_ir.py; docs/reports/application-closure/evidence/w1_goldens | Cost lowering covers a documented JS/TS subset (others abstain); no exception edges |
| I-13 | Frontend CI | Vitest exit 1; JSDOM navigation error logged | PASS | SEM-10 | docs/reports/application-closure/evidence/w1_frontend | The historical CI 'exit 1' was not reproduced from current code and its CI log is not available (no GitHub access, EXT-02); confirmation in real CI needs EXT-03. Lint has 23 pre-existing warnings (0 errors) |
| I-14 | Serialization | confidence='none' emitted where tests expect absent field | PASS | I-14; SEM-09 | tests/test_function_discovery.py:75; backend/tests/test_w1_confidence_contract.py | Stored records are normalised when read, not migrated; the frontend renders a missing value as 'none' and is not re-verified in this package (SEM-10) |
| I-15 | Diagnostics | JUnit report uploads returned HTTP 404 | BLOCKED | SEM-11 | backend/tests/test_w1_junit_upload.py | Real CI run not performed: the actual upload, artifact id and artifact download need a GitHub Actions run (EXT-03 CI approval; EXT-02 GitHub access). The historical 404's configured URL could not be inspected |
| I-16 | Security | Source extraction must never execute untrusted code | PASS | AL2-CORE-01; AL2-SAFE-03 | backend/tests/test_w1_non_executing_extraction.py; backend/tests/test_function_discovery.py (sentinel test) | The scan for execution primitives is pattern-based. Benchmark execution is a separate sandbox (AL2-SAFE-03, live) |

## Corpus denominators

Golden corpus (`evidence/w1_goldens/`, 18 cases per language, output sha256 `7163b264...` at `6e74044`; previously `e059ab42...`): 18/18 Python, 18/18 JavaScript, 18/18 TypeScript; the four required abstentions (G-12, G-13, G-15, G-16) count as pass.

Held-out corpus (`evidence/w1_heldout/`, 25 cases, labels frozen before the first run), time verdicts at `5be2cfb`:

| Language | Cases | Bounds claimed | Correct of claimed | Unsafe underestimates | Abstained of cases | Correct abstentions of abstained | Claimed on UNKNOWN_OK (adjudicated) |
|---|---|---|---|---|---|---|---|
| python | 20 | 17 | 16/17 | 0 | 3/20 | 2/3 | 1 |
| javascript | 5 | 2 | 2/2 | 0 | 3/5 | 1/3 | 0 |

H22 is counted as claimed on an UNKNOWN_OK label; it was adjudicated sound (D-W1-06) and the frozen label was not changed. Space verdicts were audited per record: 0 unsafe.

Name independence (`evidence/w1_names/`): 79/79 cases identical after renaming 343 identifiers to deceptive algorithm names.

## Why SEM-12 is not PASS

The held-out labels were written by the same agent that built the engine, in the same closure session. They were frozen before the first run, but they are not independent labels. Acceptance needs a reviewer who did not build the engine to label a fresh corpus across Python, JavaScript and TypeScript (EXT-03: independent QA reviewers). No readiness claim is made on these numbers.
