# Application closure handover

Verdict: IMPLEMENTATION_INCOMPLETE

Use the feature/application-closure-reconciled worktree next to the extracted spec, checkpoint and export. The original four acceptance matrices and the 16-item issue register remain in tracking/. Recovery evidence and per-path blob comparison are in evidence/recovery.md and evidence/recovery-inventory.csv.

DEC-AC-002 now preserves tool identifiers, paths, messages and lines while classifying ordinary Ruff and Flake8 F401 as low-severity maintainability. High-severity F821 behavior has regression coverage. From candidate/backend run the following.

```powershell
$env:DEBUG='false'
& 'M:\Samanvaya\backend\.venv\Scripts\python.exe' -m pytest -p no:cacheprovider -q --tb=line tests/test_intel_v4_analyzer_calibration.py tests/test_python_analyzer_regression.py tests/test_python_analyzer_challenger.py
```

Result: 118 passed, 6 warnings. Candidate-level release verification is pending. Do not replay live webhooks. Use the owner-approved Ollama budget recorded in the blocker ledger.
