# Local snapshot source safety

Base: b461f432bba2d4001a8109aaec61b3701caca10a.

I-11 / I-16 / AL-11: local function discovery previously followed file and directory symlinks that resolved inside the repository, and attempted to open non-regular files. Reject symlink components, path traversal and non-regular entries with explicit partial-source diagnostics. Confirm the opened descriptor is regular; use nonblocking/no-follow flags where available. This is bounded static snapshot handling, not a guarantee against concurrent malicious parent-directory replacement or all sandbox attacks.

Local test qualification: restored checkpoint 251be5f3a2b2bc9b19e32fb010fa55414e93826a with the preceding semantic fixes. The discovery service base blob matches the published base exactly. Red: 3 new focused tests failed. Green: 38 passed, 1 deselected using `pytest -q --noconftest tests/test_discovery_snapshot_safety.py tests/test_function_discovery.py -k 'not purpose_discovery_is_independent'`. Python 3.13.5, Node 22.16.0, TypeScript 5.8.3; full application dependencies unavailable and complete latest-candidate testing deferred. No acceptance or architecture PASS changes claimed.
