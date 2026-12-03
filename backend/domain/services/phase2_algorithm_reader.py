"""Production read-only reader for persisted Phase 2 PR algorithm results.

Phase 2 owns analysis, scoring and benchmarks; this module only maps its
persisted ``pr_algorithm_intelligence`` run onto Phase2AlgorithmEvidenceV1.
"""

import re

from core.database import col
from domain.models.performance_evidence import canonical_digest
from domain.models.phase2_algorithm_evidence import Phase2AlgorithmEvidenceV1

MAX_RECORDS = 2
FINISHED = ["completed", "insufficient_evidence", "unsupported"]
STATIC = {"estimated": "available", "conditional": "conditional", "partial": "conditional"}
CORRECTNESS = {"COMPATIBLE_WITHIN_TESTED_CONTRACT": "passed", "INCOMPATIBLE": "failed"}
HEX = re.compile(r"[a-f0-9]{64}$")


def _digest(value):
    """Phase 2 fingerprints may carry a version prefix; the contract needs bare sha256 hex."""
    match = HEX.search(value) if isinstance(value, str) else None
    return match.group(0) if match else canonical_digest(value)


def _median(decision, label, dataset_id):
    candidate = next((c for c in decision.get("candidates", []) if c.get("candidate") == label), None)
    dataset = next((d for d in (candidate or {}).get("datasets", []) if d.get("dataset_id") == dataset_id), None)
    timing = (dataset or {}).get("timing") or {}
    return timing.get("median") if timing.get("status") == "AVAILABLE" else None


class PersistedPhase2Reader:
    """Phase2AlgorithmEvidenceReader backed by Phase 2's own collections."""

    def __init__(self, collection=col):
        self.collection = collection

    async def read_scoped_results(self, scope):
        run = await self.collection("code_quality_runs").find_one({
            "kind": "pr_algorithm_intelligence", "organization_id": scope.organization_id,
            "project_id": scope.project_id, "repository": {"$regex": "^" + re.escape(scope.repository) + "$", "$options": "i"},
            "pr_number": scope.pr_number, "head_sha": scope.head_sha, "base_sha": scope.base_sha,
            "status": {"$in": FINISHED}}, {"_id": 0}, sort=[("completed_at", -1)])
        if not run:
            return ()
        # Current = Phase 2 still points this open PR head at this run and has not asked for authority review.
        current = not run.get("authority_review_required") and bool(await self.collection("pull_requests").find_one({
            "id": run.get("pr_id"), "project_id": scope.project_id, "head_sha": scope.head_sha,
            "algorithm_intelligence_run_id": run["run_id"], "status": "open"}))
        rows = [row for row in run.get("functions") or [] if isinstance(row, dict)
                and row.get("static_status") == "analyzed" and isinstance(row.get("current"), dict)
                and row["current"].get("source_hash")]
        rows.sort(key=lambda row: not row.get("benchmark_run_id"))
        records = []
        for row in rows[:MAX_RECORDS]:
            try:
                records.append(await self.record(scope, run, row, current))
            except (ValueError, KeyError, TypeError, AttributeError):
                records.append(None)  # malformed stored row: rejected by the caller, never fatal
        return tuple(records)

    async def authority(self, run, row):
        if not row.get("contract_id"):
            return {"state": "missing"}
        contract = await self.collection("algorithm_function_contracts").find_one({
            "contract_id": row["contract_id"], "project_id": run["project_id"],
            "organization_id": run["organization_id"]}, {"_id": 0})
        status = (contract or {}).get("status")
        if status != "APPROVED":
            return {"state": {"REVOKED": "revoked", "SUPERSEDED": "superseded"}.get(status, "missing")}
        return {"state": "approved", "contract_id": contract["contract_id"],
                "contract_revision": str(contract.get("contract", {}).get("version") or "unversioned")[:128],
                "contract_hash": _digest(contract["payload_fingerprint"])}

    async def record(self, scope, run, row, current):
        complexity = (row.get("static") or {}).get("complexity") or {}
        static_ref = canonical_digest([run["run_id"], row["current"]["function_id"], complexity])
        static_status = STATIC.get(complexity.get("status"), "unavailable")
        static = {"status": static_status, "evidence_refs": [static_ref] if static_status != "unavailable" else [],
                  "time_bound": complexity.get("time_complexity") or None,
                  "space_bound": complexity.get("space_complexity") or None,
                  "assumptions": [str(a)[:500] for a in complexity.get("assumptions") or []][:8]}
        authority = await self.authority(run, row)
        correctness = {"status": "not_run"}
        benchmark = {"status": "not_run"}
        decision = {"status": "unverified"}
        child = (await self.collection("algorithm_benchmark_runs").find_one(
            {"run_id": row["benchmark_run_id"], "project_id": scope.project_id}, {"_id": 0})
            if row.get("benchmark_run_id") else None)
        if row.get("benchmark_run_id") and not child:
            correctness = benchmark = {"status": "blocked"}
        elif child:
            child_ref = canonical_digest([child["run_id"], child.get("status"), child.get("behavioral_compatibility")])
            verdict = CORRECTNESS.get((child.get("behavioral_compatibility") or {}).get("status"))
            correctness = ({"status": verdict, "evidence_refs": [child_ref]} if verdict
                           else {"status": "blocked" if child.get("status") != "completed" else "not_run"})
            outcome = child.get("decision") or {}
            if outcome.get("policy_fingerprint") and authority["state"] == "approved":
                authority.update(policy_revision=f"{outcome.get('policy_id')}@{outcome.get('policy_version')}"[:128],
                                 policy_hash=_digest(outcome["policy_fingerprint"]))
            comparison = next((c for c in outcome.get("dataset_comparisons", [])
                               if _median(outcome, "previous", c["dataset_id"]) is not None
                               and _median(outcome, "current", c["dataset_id"]) is not None), None)
            if comparison and child.get("status") == "completed":
                measured = [comparison["dataset_id"], _median(outcome, "previous", comparison["dataset_id"]),
                            _median(outcome, "current", comparison["dataset_id"])]
                benchmark = {"status": "complete", "method_version": str(outcome.get("engine_version"))[:128],
                             "measurement_digest": canonical_digest(measured), "baseline_unit": "s", "candidate_unit": "s",
                             "baseline_value": float(measured[1]), "candidate_value": float(measured[2]),
                             "evidence_refs": [child_ref]}
            elif child.get("status") == "completed":
                benchmark = {"status": "incomparable"}
            else:
                benchmark = {"status": "blocked"}
            winner = next((c.get("winner") for c in outcome.get("dataset_comparisons", [])
                           if c.get("status") == "ELIGIBLE_WINNER" and c.get("winner")), None)
            finding = row.get("finding_status")
            if finding in {"CORRECTNESS_FAILURE", "CONSTRAINT_FAILURE"}:
                decision = {"status": "rejected"}
            elif finding == "VERIFIED_WITHIN_TESTED_WORKLOADS" and winner:
                decision = {"status": "approved", "winner": str(winner)[:128],
                            "decision_digest": canonical_digest(outcome), "evidence_refs": [child_ref]}
        if authority["state"] == "approved" and "policy_hash" not in authority:
            authority = {"state": "unsupported"}  # an approved contract without a pinned decision policy is incomplete
        return Phase2AlgorithmEvidenceV1.model_validate({
            "schema_version": "phase2-algorithm-evidence-v1", "org_id": run["organization_id"],
            "project_id": run["project_id"], "repo_id": run["repository"], "revision": run["head_sha"],
            "report_id": run["run_id"], "candidate_id": row["current"]["function_id"][:128],
            "source_hash": _digest(row["current"]["source_hash"]), "authority": authority, "static": static,
            "correctness": correctness, "benchmark": benchmark, "decision": decision,
            "current": current, "provenance": "phase2_persisted"})
