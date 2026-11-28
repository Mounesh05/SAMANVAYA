# Recovery on 2026-11-28

Original archive SHA-256 values

- samanvaya-application.zip `da137451819c223c8c7da134da0314d698ce6d6cee0c042d440dd5891c5126ad`
- SAMANVAYA_Closure_Checkpoint.zip `23217e9a9233a3ceb8207df30cfb094e36eb564caea6156343151d5656962181`
- SAMANVAYA_Complete_Application_Closure.zip `f035eb185138acc3243c5fc8fe30d123d0b50376c08be6e1e3841ec83f498d87`

All three specification manifests verified (78, 36 and 14 entries). The bundle prerequisite was b37deadf6364d4b72e400aaedcdc414726d7567c. The recovered branch tip was 48d5655126c75ab3a38a49e78cdf8d6085f80af3. After fetching origin, git rev-list --left-right --count origin/testing...feature/application-closure returned 0 and 2. Four other registered worktrees had 12, 10, 11 and 6 status entries. Their work was left in place.

The attached inventory compares Git blob IDs for each path. The only existing file changed by the export was .gitignore. The export added 146 bytecode files, a packaging script and 26 implementation/fixture files. No tracked path was absent.

Independent MongoDB and findings verification passed seven tests, including disposable mongod restart, deduplication, and the five checkpoint completeness tests. From candidate/backend in PowerShell:

```powershell
$env:DEBUG='false'
$env:SAMANVAYA_MONGO_TESTS='1'
$env:SAMANVAYA_TEST_MONGOD='C:\Program Files\MongoDB\Server\8.3\bin\mongod.exe'
& 'M:\Samanvaya\backend\.venv\Scripts\python.exe' -m pytest -p no:cacheprovider --tb=line -q tests/test_pr_algorithm_mongo.py tests/test_ac_findings_completeness.py
```

Public GET /repos/pallets/click/pulls/3902 returned a closed PR with 6 changed files at base 8abb77a8432e03ed14a95f972b44f905279415a7 and head 7996a89c5a4ce1c451e2e1c9c5a00eb0c844d4ce. Application workflow validation remains pending.

The local Docker engine enforced cpu.max = 50000 100000, memory.max = 134217728 and pids.max = 32 under a disposable no-network, read-only benchmark image. This verifies host capability only.
