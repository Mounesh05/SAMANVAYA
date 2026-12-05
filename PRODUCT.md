# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Every role in an engineering organisation uses Samanvaya regularly (confirmed: "all users use regularly"). Roles: Developer, Lead, PM, QA, DevOps, HR, CEO, Admin. Each lands on its own dashboard.

- Developers, QA, DevOps, Leads: desk-bound, many visits a day, working queues (tasks, PRs, tests, pipelines, review queue). They need density and speed.
- PM, HR, CEO: review delivery health, risk, people and performance. They need the decision or risk surfaced first, with evidence one click away.
- Admin: provisions employees, projects and integrations. Self-registration is off by default.

## Product Purpose

Samanvaya ("coordination") joins project management, GitHub sync, QA evidence, static code analysis, CI/CD evidence, release gating and engineering-performance workflows in one tenant-scoped system. Success: each role sees the true state of delivery, backed by evidence, and can act on it without leaving the tool.

## Positioning

An evidence-first engineering operations system. Scores, release decisions and AI advice are tied to verifiable sources (commits, CI runs, test results, file:line citations). The product refuses fabricated numbers.

## Operating Context

- React/Vite web app over a FastAPI + MongoDB backend. Optional local LLM (Ollama) writes explanations; it is advisory and may be unavailable.
- AI output appears in: CI/CD log analysis, PR analysis, code-quality interpretation, algorithm intelligence, AI evaluation and recommendations. AI advice can be grounded (with citations) or ungrounded, and it can fail on its own while the rest of the app works.
- Release review chains merge commit, test evidence, QA verification, DevOps decision and observed deployment.

## Capabilities and Constraints

- UX-CONTRACT.md is binding for scoring/performance screens: native selects, inline status is primary and toasts are supplemental, explicit loading/empty/failed/retry states, entered notes kept on failure, no fabricated score/confidence/grade fallbacks, and legacy numbers labelled historical/unverified.
- An auth or permission failure must never be described as an AI/Ollama outage.
- Sessions can be revoked server-side. A 401 leads to a refresh, then to /login?expired=true.
- Light and dark themes both exist; the choice is stored per browser.

## Brand Commitments

- Name: SAMANVAYA.
- The two-halves "S" logo mark may be redrawn if the new one is better (user-approved). Its idea, two halves meeting at the centre, is the brand's own coordination story.
- No other visual asset is binding.

## Evidence on Hand

- Demo credentials: DEMO_CREDENTIALS.txt. Do not publish them.
- No customer logos, testimonials or benchmarks exist. Do not invent any.

## Product Principles

1. Evidence before assertion: every number, verdict and AI claim shows where it came from, or says plainly that it has no source.
2. Each role's first screen answers "what needs me now?"
3. AI is an advisor, never an authority. It is visibly marked, grounded where possible, and never blocks work when it fails.
4. Failures are specific and recoverable. Say what happened, what is kept, and what to do next.
5. Calm under load: dense where people work, quiet where people decide.

## Accessibility & Inclusion

WCAG 2.2 AA: keyboard reachable, visible focus, role="alert"/"status" on live feedback (already used), and colour never the only signal for status or risk.
