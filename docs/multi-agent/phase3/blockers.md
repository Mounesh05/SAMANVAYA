# Phase 3 blockers and owner gates

| Gate | State | Required before claiming completion |
|---|---|---|
| Phase 2 live adapter and handoff | **BLOCKED** | Phase 2 owner acceptance, authoritative persisted schema/version, real source/candidate identity, current contract authority, and integration tests. |
| Live Ollama specialist inference | **NOT RUN** | Authorized isolated model, approved host budget, actual model/digest receipts, and successful/timeout/invalid-output runs. |
| Live factual-quality evaluation | **BLOCKED** | Predeclared held-out Python/JS/TS corpus, independent reviewers, approved paired protocol, and measured accuracy gates. |
| Live latency, token/cost, CPU/GPU/RAM/VRAM capacity | **BLOCKED** | Approved resource budget and measured counterbalanced runs; controlled timings are not substitutes. |
| Real Mongo reliability | **PARTIAL** | Disposable MongoDB 8.3 verified manual admission, competing workers, process exit after checkpoint, and single publication with scripted inference. Cross-process distinct-job quota, additional crash points, in-flight real-model cancellation, and failover remain open. |
| Live GitHub trigger and external authorization | **BLOCKED** | Owner-approved pilot identity and real authorized PR/CI evidence. No automatic webhook trigger was added. |
| Browser acceptance and current-permission behavior | **BLOCKED** | Owner performs authenticated browser review, including roles/tenants, keyboard/mobile, refresh, history, denied actions, and API/database correlation. |
| Human approval pause/resume | **NOT IMPLEMENTED** | Only if an applicable policy requires approval for a PR advisory: define independent reviewer scope, exact request/evidence/policy binding, expiry/revocation, durable same-job resume, and duplicate/replay tests. |
| Independent recommendation adjudication | **BLOCKED** | Independent technical correctness and grounding labels; report raw and accepted metrics separately. |
| Final integration candidate | **BLOCKED** | After Phase 2 owner acceptance, test the exact integrated SHA and obtain owner review. No merge or publication is authorized by this work. |
