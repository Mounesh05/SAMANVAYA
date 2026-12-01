# Phase 3 implementation inventory

Source branch: `feature/multi-agent-system`
Base: local `testing` commit `d75db857c9f622b25523db0d5f2e95d5170ac6cc`
Implementation commit: `62316bd4b5e9bd1e2b7dec39e07390c0c7693157`

| Area | Existing implementation and Phase 3 disposition |
|---|---|
| Legacy agents | Kept the existing supervisor, its six historical task paths, routes, permissions, and persistence contracts. The PR graph is a separate capability; Meeting and HR do not enter it. |
| Collaborative graph | Reused `backend/agents/pr_multi_agent.py` and LangGraph. Code hands typed output to QA; durable execution conditionally includes Security, CI/CD, and DevOps only when their evidence is verified and applicable. There are no free-form tools or autonomous actions. |
| Evidence and claims | `backend/domain/services/pr_multi_agent_evidence.py` pins authorized source, CI, verified security, and release evidence. `backend/domain/models/pr_multi_agent.py` defines typed, bounded claims and reports. Reconciliation checks exact observation identity/value, leaves interpretations advisory, detects scoped disagreements, and consolidates duplicate facts with provenance. |
| Phase 2 boundary | `backend/domain/models/phase2_algorithm_evidence.py` defines a versioned read-only contract and a synthetic-only fixture suite. No live Phase 2 reader is wired; the former unversioned adapter is removed from this graph. |
| Durable execution | `backend/domain/services/pr_workflow_durable.py` and `backend/repositories/pr_workflow_repository.py` retain immutable jobs, bounded retries, checkpoints, fenced workers, freshness checks, cancellation, and Mongo-backed admission coordination. |
| API and authorization | Existing manual workflow API and current project/tenant/actor authorization are reused. The feature remains gated; no automatic webhook entrypoint or new role was added. |
| Frontend | `frontend/src/components/github/ManualPRAnalysisPanel.jsx` shows specialist outcomes, consumed claim lineage, evidence limitations, latency/model metadata, and corroboration. Focused frontend tests, lint, and production build passed. |
| Existing quality and approvals | Code Quality, dependency evidence, Algorithm Intelligence, release management, and the existing business-action HITL service remain separate. This read-only PR advisory does not request approval or alter release state. |

## Current assessment

The controlled collaborative path, evidence boundaries, deterministic validation, durable workflow behavior, and UI trace are implemented. The live Phase 2 handoff, live model qualification, real-Mongo multi-process proof, authenticated browser acceptance, independent semantic adjudication, and policy-triggered approval pause/resume remain unverified or blocked; see [acceptance-status.csv](acceptance-status.csv) and [blockers.md](blockers.md).
