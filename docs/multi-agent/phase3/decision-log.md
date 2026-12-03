# Phase 3 decision log

| Decision | Rationale and consequence |
|---|---|
| Build from local `testing` commit `d75db857c9f622b25523db0d5f2e95d5170ac6cc` in the separate `M:\Samanvaya-MultiAgent` worktree. | Matches the blueprint. The independently developing `M:\Samanvaya` Phase 2 worktree was not modified. |
| Repair and extend the existing PR LangGraph rather than create another orchestration system. | Preserves current supervisor and product contracts while making evidence sharing explicit. |
| Keep the collaborative feature gated and read-only; do not add automatic triggers, release approvals, merge/deploy controls, roles, or arbitrary tools. | Manual pilot and external authorization gates are not complete. AI remains advisory and deterministic systems retain authority. |
| Treat Phase 2 as unavailable until its owner supplies an accepted, authoritative persisted interface. | The new v1 contract accepts synthetic fixtures only in tests. No fixture, old adapter, or static estimate is represented as live Phase 2 evidence. |
| Use a fixed, evidence-conditioned graph with bounded inputs, model timeouts, three durable attempts, and no negotiation loop. | Avoids forced specialists and unbounded autonomy; missing evidence is explicit. |
| Reuse the existing redactor, evidence services, Mongo collection, feature gates, and UI panel. | Avoids competing helpers and preserves existing behavior. |
| Do not add a human-approval pause to a read-only advisory absent a policy trigger. | The blueprint says advisory-only analysis generally needs no HITL. Existing HITL handles business actions; wiring an approval would imply authority the PR workflow does not have. If policy later requires review, implement a separately authorized, durable, identity-bound pause/resume path. |
| Keep deterministic claim reconciliation as the current synthesis boundary. | No new recommendation engine or model-generated authority was introduced. Ranked action recommendations and independent adjudication remain a documented gap rather than a claimed feature. |
| Separate controlled evidence from live qualification. | Scripted responses verify graph plumbing and exact validators, not model accuracy, latency, resource use, or human acceptance. |
| Preserve the immutable report body on historical reads. | Status and response headers carry currentness. Synchronized task lookup uses its stored revision and retains its local-only contract. |
| Commit locally only. | No push, merge, deployment, external repository change, or Phase 2 integration was performed. |
| Adopt only existing applicable approval policies. | The read-only report does not require a new approval. Existing release, QA, and employee approval flows keep their authority. |
| Share durable identity between manual and verified automatic intake for the same owner and snapshot. | Automatic policy is default off, with a designated current project actor. Signed HTTP receipts enter the existing webhook worker and upstream revision is rechecked before durable admission. |
| Retain every conflicting authoritative value for the same fact identity. | Subject, pinned revision, scope, measurement type and unit define comparability. Repetition does not establish truth. Distinct source and observation identities remain auditable. |
