# Follow-up to semantic and snapshot review

Base: 17533494af50a05c405519087a5e574338356f29.

- I-02 / I-03 / I-04 / I-06: conservatively invalidate duplicate nested declarations and global/nonlocal writes; distinguish comprehension-local iteration targets from outward walrus bindings. Wildcard imports prevent static global/builtin resolution while allowing unambiguous local functions. This does not prove arbitrary Python dynamic dispatch or reflection.
- I-11 / I-16: disclose symlink directories excluded from local snapshot enumeration, even when not explicitly requested.
- I-13 / CI: use a synchronous generator fixture for the in-memory Mongo client; construction and cleanup are synchronous. This addresses the strict asyncio fixture errors observed in GitHub run 46223814735.
- Security CI: annotate the SHA-1 synthetic Git-shaped fixture identifier as non-security use (usedforsecurity=False), preserving historical fixture identities and leaving actual security hashing and Bandit policy untouched.
- I-15: prior hosted GitHub artifact publication succeeded (artifact 15295460299), but the configured direct upload endpoint returned 404. No change made to endpoint, standing webhook, credentials, or failure policy; live endpoint validation remains pending.

Local red: 7 failures, 9 passes on new and previous focused tests. Local green: 124 passed, 2 deselected using PYTHONPATH=. pytest -q --noconftest tests/test_semantic_module_rebinding.py tests/test_discovery_snapshot_safety.py tests/test_semantic_ir_traversal.py tests/test_semantic_algorithm_goldens.py tests/test_function_discovery.py -k 'not cached_discovery and not purpose_discovery_is_independent'. Local restored source is 251be5f plus earlier changes; the published cost engine has later changes and the same anchored patch was applied with its existing unresolved-effect guard. CI code changes are grounded in hosted failures; full backend dependencies and Bandit are unavailable locally. Fresh hosted CI must qualify the exact published candidate. No acceptance or architecture PASS changes claimed.
