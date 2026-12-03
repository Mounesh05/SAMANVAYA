# Phase 3 implementation inventory

Source branch: `feature/multi-agent-system`
Base: local `testing` commit `d75db857c9f622b25523db0d5f2e95d5170ac6cc`
Implementation commit: `f9448b79a2f7e0b7bda1e9687bbc4a7be9de5fcb`

| Area | Existing implementation and Phase 3 disposition |
|---|---|
| Legacy agents | Kept the existing supervisor, its six historical task paths, routes, permissions, and persistence contracts. The PR graph is a separate capability; Meeting and HR do not enter it. |
| Collaborative graph | Reused `backend/agents/pr_multi_agent.py` and LangGraph. Code hands typed output to QA; durable execution conditionally includes Security, CI/CD, and DevOps only when their evidence is verified and applicable. There are no free-form tools or autonomous actions. |
| Evidence and claims | `backend/domain/services/pr_multi_agent_evidence.py` pins authorized source, CI, verified security, and release evidence. `backend/domain/models/pr_multi_agent.py` defines typed, bounded claims and reports. Reconciliation checks exact observation identity/value, leaves interpretations advisory, detects scoped disagreements, and consolidates duplicate facts with provenance. |
| Phase 2 boundary | `backend/domain/models/phase2_algorithm_evidence.py` defines a versioned read-only contract and a synthetic-only fixture suite. No live Phase 2 reader is wired; the former unversioned adapter is removed from this graph. |
| Durable execution | `backend/domain/services/pr_workflow_durable.py` and `backend/repositories/pr_workflow_repository.py` retain immutable jobs, bounded retries, checkpoints, fenced workers, freshness checks, cancellation, and Mongo-backed admission coordination. |
| API and authorization | Existing manual workflow API and current project/tenant/actor authorization are reused. Signed GitHub delivery can submit to the same durable workflow through a designated current project actor. Automatic intake defaults off. |
| Frontend | `frontend/src/components/github/ManualPRAnalysisPanel.jsx` shows specialist outcomes, consumed claim lineage, evidence limitations, latency/model metadata, and corroboration. The panel also renders deterministic dependency guidance and every conflicting authoritative value. Full frontend tests, lint and build passed. |
| Existing quality and approvals | Phase 3 uses verified Code Quality dependency receipts and applies existing component and remediation rules. Algorithm Intelligence, release management and business-action approval keep their authority. This read-only PR advisory does not request approval or alter release state. |

## Current assessment

Controlled collaboration, dependency recommendations, authoritative conflict reconciliation, signed intake, rollback and MongoDB multiprocess proof are implemented and tested. Live Phase 2, live model qualification, authenticated delivery and browser acceptance, and independent semantic adjudication remain open. Current approval policy requires no Phase 3 pause; see [acceptance-status.csv](acceptance-status.csv) and [blockers.md](blockers.md).
