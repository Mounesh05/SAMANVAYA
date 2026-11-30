# Repository instructions

## Context efficiency

- Prefer symbol searches and targeted line-range reads.
- Read complete files when necessary for architectural understanding, cross-function correctness, security review or comprehensive verification.
- Avoid repeatedly reading unchanged files and unnecessarily rerunning unaffected tests.
