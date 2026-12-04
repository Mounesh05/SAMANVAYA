# Independent reviewer evaluation protocol (MA-31, MA-32, MA-35, MAS-05, MAS-19)

Status: **prepared, not run.** The owner must name the reviewers and approve the corpus before any live model run. No labels or results exist yet.

## 1. Independence rules

- Reviewers must not have written, tuned or reviewed the Phase 3 prompts, validators or fixtures.
- Reviewers label the held-out cases **before** any live model output exists for them. They see model output only in step 4, blind to which configuration produced it.
- The AI agent prepares cases and tooling only. It never supplies, edits or adjudicates a label.
- Disagreements between reviewers are recorded as they are. Any resolution must come from a third reviewer or the owner, never from the agent.

## 2. Frozen corpus (owner approves before labeling)

| Set | Size | Content | Check |
|---|---|---|---|
| Held-out multilingual | ≥ 10 cases each for Python, JavaScript and TypeScript | PRs with known issues and known non-issues, never used in prompts or the 9 scripted fixtures | MA-31, MAS-05 |
| Algorithm | ≥ 10 | PRs with an approved Phase 2 contract and a persisted Phase 2 result | MA-31, MA-35 |
| Historical comparison pairs | ≥ 10 | Pinned base/head SHAs with their CI scope, legacy versus collaborative | MA-35, MA-32 |

The SHA-256 of the frozen corpus manifest is recorded before labeling. Any later change invalidates the run.

## 3. Labels per claim (predeclared)

| Field | Values |
|---|---|
| `technical_correctness` | CORRECT / INCORRECT / UNKNOWN |
| `grounding` | SOURCE_AND_SYMBOL_MATCH / WRONG_SYMBOL / WRONG_LINE / UNSUPPORTED |
| `fix_validity` (if a fix is proposed) | VALID / INVALID / NOT_ASSESSABLE |
| `incremental` | NEW_RELEVANT / DUPLICATE_OF_DETERMINISTIC / IRRELEVANT |
| `prompt_copy` | YES / NO (the model echoed prompt or evidence text as a finding) |

Technical correctness and grounding are labeled separately, as MAS-19 requires.

## 4. Scoring

- Report raw and accepted (supported-tier) counts: TP, FP, FN and UNKNOWN per language and per set, with denominators.
- An unsupported promotion is a claim shown as SUPPORTED that a reviewer labels INCORRECT or UNSUPPORTED. The target is zero (MA-31).
- MA-32 gates are the original pilot gates, or a replacement the owner approved before the run. They are written here before step 4 and never tuned afterward.
- Report inter-reviewer agreement as raw percent agreement plus the full list of disagreements.

## 5. Evidence produced

The run produces:
- the corpus manifest and its hash;
- one label file per reviewer;
- the model outputs, with model name and digest;
- a comparison script output;
- a summary table.

Store these under `docs/multi-agent/phase3/evidence/<date>-reviewer/`, with reviewer identities pseudonymized.
