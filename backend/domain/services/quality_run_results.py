"""Persistence contract shared by manual and GitHub revision analyses."""
import hashlib
import json
from datetime import datetime, timedelta, timezone

from intelligence.algorithms.discovery.service import source_language
from intelligence.quality_engine import QualityEngine, snapshot_context_diagnostic
from intelligence.risk_engine import RiskEngine

RUN_TIMEOUT_SECONDS = 900


def run_deadline():
    return (datetime.now(timezone.utc) + timedelta(seconds=RUN_TIMEOUT_SECONDS)).isoformat()


def policy_digest(quality_policy, risk_policy):
    """Stable identity of the effective quality + risk policy (CQ-02/CQ-04)."""
    if quality_policy is None and risk_policy is None:
        return None
    raw = json.dumps({"quality": quality_policy, "risk": risk_policy}, sort_keys=True, default=str)
    return "policy-" + hashlib.sha256(raw.encode()).hexdigest()[:16]


def expired(run):
    deadline = run.get("work_deadline")
    return (run.get("status") in ("pending", "running") and isinstance(deadline, str)
            and deadline <= datetime.now(timezone.utc).isoformat())


def score_explanation(quality, policy, static_components=None):
    """CQ-15/CQ-17: how the existing engine produced the quality score, from its own outputs.

    Missing dimensions are excluded and the configured weights of the measured ones
    are renormalised; that is shown, not hidden. No new formula is introduced.
    """
    weights = (policy or {}).get("weights") or {}
    penalties = (quality or {}).get("penalties") or {}
    if (quality or {}).get("quality_score") is None or not weights:
        return None
    measured = [dim for dim in weights if penalties.get(dim) is not None]
    total = sum(weights[dim] for dim in measured)
    dimensions = [{"dimension": dim, "configured_weight": weights[dim], "measured": dim in measured,
                   "penalty": penalties.get(dim), "score": (quality.get("dimension_scores") or {}).get(dim),
                   "effective_weight": round(weights[dim] / total, 4) if dim in measured and total else None}
                  for dim in weights]
    weighted = sum(weights[dim] * penalties[dim] for dim in measured) / total if total else None
    return {"formula": "quality = round(100 - sum(effective_weight * penalty)) over measured dimensions, clamped to 0..100",
            "renormalized": len(measured) < len(weights), "weighted_penalty": round(weighted, 2) if weighted is not None else None,
            "dimensions": dimensions, "static_security_components": static_components}


async def measure_quality(evidence, paths, baseline=None):
    tools = set(evidence.tools_executed) - {"ast-test-discovery"}
    measured = bool(evidence.files_analyzed and tools)
    engine = QualityEngine()
    quality = await engine.calculate(evidence) if measured else {}
    quality_policy = await engine.effective_policy(evidence) if measured else None
    measured = measured and quality.get("quality_score") is not None
    risk_engine = RiskEngine()
    risk = await risk_engine.analyze_evidence(evidence, baseline) if measured else {}
    risk_policy = await risk_engine.effective_policy(evidence, baseline) if measured else None
    supported = any(source_language(path) for path in paths)
    state = ("partial" if evidence.tools_skipped or evidence.analysis_quality.confidence < 1
             else "available") if measured else ("failed" if supported else "unsupported")
    reason = evidence.analysis_quality.reason
    if not supported and not measured:
        reason = "No selected Python, JavaScript or TypeScript file on this revision."
    result = {
        "status": "completed" if measured else state, "analysis_scope": "code_quality",
        "quality_analysis_status": state, "quality_unavailable_reason": reason,
        "quality_score": quality.get("quality_score"), "quality_grade": quality.get("quality_grade"),
        "quality_gate": engine.gate(evidence) if measured else None,
        "risk_score": risk.get("risk_score"), "risk_level": risk.get("risk_level"),
        "quality_dimensions": quality.get("dimension_scores", {}), "risk_dimensions": risk.get("dimension_scores", {}),
        "risk_factors": risk.get("risk_factors", []), "commit_sha": evidence.commit_sha,
        "quality_policy": quality_policy, "risk_policy": risk_policy,
        "score_explanation": score_explanation(quality, quality_policy,
                                               engine.static_security_breakdown(evidence) if measured else None),
        "risk_score_explanation": risk.get("explanation"),
        "policy_digest": policy_digest(quality_policy, risk_policy),
        "files_analyzed": evidence.files_analyzed, "language": evidence.primary_language,
        "detected_languages": evidence.detected_languages, "tools_executed": evidence.tools_executed,
        "tools_skipped": evidence.tools_skipped, "execution_provenance": evidence.execution_provenance,
        "analysis_quality": evidence.analysis_quality.model_dump(mode="json"),
        "analysis_confidence": evidence.analysis_quality.confidence, "analysis_duration_ms": evidence.analysis_duration_ms,
        "testing": evidence.testing.model_dump(mode="json"),
        "dependency_advisory_provenance": evidence.security.dependency_advisory_provenance or None,
        "dependency_advisories": (evidence.security.dependency_vulnerabilities
                                  if evidence.security.dependency_advisory_provenance else None),
        "dependency_scope": evidence.security.dependency_scope or None,
        "complexity": evidence.complexity.model_dump(mode="json") if measured and evidence.complexity.is_available else None,
        "duplication": evidence.duplication.model_dump(mode="json") if measured else None,
        "function_discovery": evidence.function_discovery.model_dump(mode="json"),
    }
    result["measurement_status"] = measurement_status(result) if measured else None
    return result


DEPENDENCY_SKIPS = frozenset({"dependency-advisories-offline", "npm-audit:package-manifest-unavailable"})
COVERAGE_SKIPS = frozenset({"coverage", "pytest"})


def measurement_status(result):
    """Separate measurement states, so environment limits are not shown as static tool failures.

    * static analysis: analyzers that ran or were skipped in the isolated worker.
    * local dependency audit: always disabled in the network-isolated worker.
    * dependency evidence: verified external (GitHub Actions) evidence for the components
      that govern this scope - complete, partial or unmeasured.
    * coverage: imported coverage for this exact revision, or unmeasured with its reason.
    """
    skipped = set(result.get("tools_skipped") or [])
    static_skips = sorted(tool for tool in skipped - DEPENDENCY_SKIPS - COVERAGE_SKIPS
                          if not tool.startswith(("pip-audit", "npm-audit", "safety")))
    scope = result.get("dependency_scope") or {}
    provenance = result.get("dependency_advisory_provenance") or {}
    if provenance.get("scope") == "complete":
        dependency = "complete"
    elif provenance:
        dependency = "partial"
    else:
        dependency = "unmeasured"
    testing = result.get("testing") or {}
    coverage = ("measured" if testing.get("coverage_percentage") is not None
                else "partial" if testing.get("coverage_status") == "partial" else "unmeasured")
    isolated = (result.get("execution_provenance") or {}).get("method") == "quality-snapshot-v1"
    return {
        "static_analysis": {"state": "partial" if static_skips else "measured", "skipped_tools": static_skips},
        "local_dependency_audit": "disabled_network_isolated" if isolated else "not_run",
        "dependency_evidence": {
            "state": dependency, "scope_state": scope.get("state"),
            "applicable_components": len(scope.get("applicable_components") or []),
            "measured_components": len(provenance.get("components") or []) if provenance else 0,
            "unmeasured_reasons": sorted({item.get("reason") or item.get("status") for item in scope.get("components", [])
                                          if item.get("applicable") and item.get("status") != "complete"}
                                         - {None}),
            "unsupported_inputs": scope.get("unsupported_inputs") or [],
            "ungoverned_count": scope.get("ungoverned_count") or 0,
            "evidence_recorded": bool(scope),
        },
        "coverage": {"state": coverage, "reason": testing.get("coverage_unavailable_reason")},
    }


def quality_findings(evidence):
    return list({f.id: f for f in [*evidence.static_findings, *evidence.security.findings]}.values())


FINDINGS_STORAGE_LIMIT = 500  # Resource bound on stored rows per run, not an evidence threshold.
_SEVERITY_ORDER = ("critical", "high", "medium", "low", "info")


def _storage_priority(finding):
    severity = getattr(finding.severity, "value", finding.severity)
    rank = _SEVERITY_ORDER.index(severity) if severity in _SEVERITY_ORDER else len(_SEVERITY_ORDER)
    return rank, finding.file_path, finding.line_number or 0, finding.rule_id, finding.id


async def store_findings(collection, run_id, project_id, org_id, findings):
    """Persist at most FINDINGS_STORAGE_LIMIT findings, highest priority first.

    DEF-AC-001 / CQ-48: a positional cut dropped findings in analyzer order, so
    criticals could be lost, and the run reported the cut count as the total.
    Returns the run fields that disclose the detected total and any truncation.
    """
    kept = sorted(findings, key=_storage_priority)[:FINDINGS_STORAGE_LIMIT]
    if kept:
        await collection.insert_many([
            {**f.model_dump(mode="json", exclude={"code_snippet"}), "run_id": run_id,
             "scope": "project_context" if snapshot_context_diagnostic(f.source_tool, f.rule_id) else "source",
             "repository_id": project_id, **({"org_id": org_id} if org_id else {})} for f in kept
        ])
    return {"findings_detected": len(findings), "findings_count": len(kept),
            "findings_truncated": len(findings) > len(kept)}
