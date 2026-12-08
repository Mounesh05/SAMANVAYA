"""
Risk Engine (Main Interface for Intelligence Layer).
Central coordinator for all risk calculations and evidence building.

This is the main entry point for Layer 5 (Intelligence Engine).
NO LLM - pure computation and rule-based analysis.

NOTE: This is the SIMPLE risk engine for basic metrics.
For DEEP ANALYSIS, use EvidenceBuilder + CodeAgent directly (see github_service.py)
"""

from typing import Dict, Any, Optional, TYPE_CHECKING
from intelligence.pr_risk import assess
from intelligence.rules.risk_rules import DORA_2023_HIGH_PERFORMER_PCT, DORA_2023_MEDIUM_PERFORMER_PCT
from repositories.pr_repository import PRRepository
from repositories.sprint_repository import SprintRepository
from repositories.story_repository import StoryRepository
from repositories.task_repository import TaskRepository
from domain.services.risk_config_service import get_risk_config_service

if TYPE_CHECKING:
    from intelligence.evidence.models import CodeQualityEvidence
    from intelligence.baselines.repository_baseline import RepositoryBaseline



def _risk_weights(config) -> dict:
    return {
        "alpha_size_zscore": config.risk_weights.alpha_size_zscore,
        "beta_hotspot": config.risk_weights.beta_hotspot,
        "gamma_dependency": config.risk_weights.gamma_dependency,
        "delta_missing_tests": config.risk_weights.delta_missing_tests,
        "epsilon_security": config.risk_weights.epsilon_security,
        "zeta_complexity": config.risk_weights.zeta_complexity,
    }


def _plain(value):
    """JSON-safe copy of a config sub-model (pydantic model, dict or None)."""
    if value is None:
        return None
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return dict(value) if isinstance(value, dict) else str(value)

class RiskEngine:
    """
    Central risk calculation engine for SIMPLE analysis.
    Coordinates all metrics calculators using formulas (NO AI, NO TOOLS).
    
    For DEEP analysis with static analyzers and AI, use AnalyzerRegistry directly.
    
    Uses configurable risk weights and thresholds from database (with fallback to defaults).
    """

    def __init__(self):
        self.pr_repo = PRRepository()
        self.sprint_repo = SprintRepository()
        self.story_repo = StoryRepository()
        self.task_repo = TaskRepository()
        self._config_service = get_risk_config_service()
    
    async def _classify_risk_level(
        self,
        risk_score: int,
        project_id: Optional[str] = None
    ) -> str:
        """
        Classify risk score using configurable thresholds.
        
        Args:
            risk_score: Integer 0-100
            project_id: Optional project ID for project-specific thresholds
        
        Returns:
            Risk level: CRITICAL|HIGH|MEDIUM|LOW
        """
        config = await self._config_service.get_configuration(project_id)
        thresholds = config.risk_thresholds
        
        if risk_score >= thresholds.critical:
            return "CRITICAL"
        elif risk_score >= thresholds.high:
            return "HIGH"
        elif risk_score >= thresholds.medium:
            return "MEDIUM"
        else:
            return "LOW"

    async def analyze_pull_request(
        self,
        pr_id: str,
        files_changed: int = None,
        lines_added: int = None,
        lines_deleted: int = None,
        changed_files: list[str] = None,
        commit_count: int = None,
        tests_passed: int = 0,
        tests_failed: int = 0,
        previous_coverage: float = None,
        current_coverage: float = None,
        ci_status: str = None,
        files_truncated: bool = False,
    ) -> Dict[str, Any]:
        """Review priority, merge gate and missing evidence for a pull request (see intelligence/pr_risk.py)."""
        if files_changed is None:
            pr_data = await self.pr_repo.find_by_id(pr_id)
            if pr_data:
                files_changed = pr_data.get("files_changed_count")
                commit_count = pr_data.get("commit_count")

        if tests_failed:
            ci_status = "failing"
        elif ci_status is None and tests_passed:
            ci_status = "passing"
        lines = None if lines_added is None and lines_deleted is None else (lines_added or 0) + (lines_deleted or 0)
        result = assess(files_changed, lines, changed_files or [], ci_status,
                        coverage_known=current_coverage is not None, files_truncated=files_truncated)
        if None not in (previous_coverage, current_coverage) and current_coverage < previous_coverage:
            result["risk_factors"].append("Coverage decreased")
        return {
            "pr_id": pr_id,
            **result,
            "metrics": {
                "files_changed": files_changed,
                "lines_added": lines_added,
                "lines_deleted": lines_deleted,
                "commit_count": commit_count,
                "tests_passed": tests_passed,
                "tests_failed": tests_failed,
            },
        }

    async def analyze_sprint(
        self,
        sprint_id: str,
        stories_data: Dict = None,
    ) -> Dict[str, Any]:
        """
        Analyze a sprint and return Plan vs Reality evidence.
        
        This is the core intelligence for sprint health.
        
        Args:
            sprint_id: Sprint ID
            stories_data: Optional dict with pre-calculated story metrics
        
        Returns:
            Evidence package with sprint health and delivery risk
        """
        # Fetch sprint data
        sprint = await self.sprint_repo.find_by_id(sprint_id)
        if not sprint:
            return {"error": "Sprint not found"}
        
        # Use provided data or query from stories in the database
        if stories_data:
            total_stories = stories_data.get("total_stories") or 0
            completed_stories = stories_data.get("completed_stories") or 0
            in_progress_stories = stories_data.get("in_progress_stories") or 0
            blocked_stories = stories_data.get("blocked_stories") or 0
            total_points = stories_data.get("total_points") or 0
            completed_points = stories_data.get("completed_points") or 0
            original_points = stories_data.get("original_points") or total_points
        else:
            # Same work items as sprint health, so both report the same counts.
            from domain.services.sprint_service import sprint_work, work_points
            items, blocked = await sprint_work(self.story_repo, self.task_repo, sprint_id)
            done = [i for i in items if i.get("status") == "done"]
            total_stories, completed_stories, blocked_stories = len(items), len(done), len(blocked)
            in_progress_stories = sum(1 for i in items if i.get("status") == "in_progress")
            total_points, completed_points = work_points(items), work_points(done)
            original_points = sprint.get("original_points") or total_points
        
        from intelligence import sprint_risk
        elapsed = sprint_risk.elapsed_share(sprint.get("start_date"), sprint.get("end_date"), sprint.get("status") or "planning")
        result = sprint_risk.assess(completed_points, total_points, blocked_stories, elapsed)
        if original_points and total_points > original_points:
            result["risk_factors"].append(f"Scope increased {(total_points - original_points) / original_points:.0%}")
        return {
            "sprint_id": sprint_id,
            **result,
            "metrics": {
                "total_stories": total_stories,
                "completed_stories": completed_stories,
                "in_progress_stories": in_progress_stories,
                "blocked_stories": blocked_stories,
                "total_points": total_points,
                "completed_points": completed_points,
            },
        }

    async def analyze_deployment(
        self,
        deployment_id: str,
        ci_data: Dict = None,
        deployment_data: Dict = None,
    ) -> Dict[str, Any]:
        """
        Analyze a deployment and return CI/CD health evidence.
        
        Args:
            deployment_id: Deployment ID
            ci_data: CI/CD metrics
            deployment_data: Deployment history metrics
        
        Returns:
            Evidence package with deployment risk
            
        Note:
            Returns risk_score=None (not 0) when data is insufficient.
            None = unavailable, 0 = measured zero risk.
        """
        # Require actual data — do not use hardcoded defaults
        if not ci_data or not deployment_data:
            return {
                "error": "ci_data and deployment_data are required for deployment analysis",
                "deployment_id": deployment_id,
                "risk_score": None,  # None = unavailable, not 0
                "risk_level": "unknown",
                "risk_factors": ["Insufficient data for analysis"],
                "metrics": {},
            }
        
        evidence = await self._build_simple_deployment_evidence(
            deployment_id=deployment_id,
            **ci_data,
            **deployment_data,
        )
        
        return evidence
    
    async def _build_simple_deployment_evidence(
        self,
        deployment_id: str,
        builds_total: int,
        builds_passed: int,
        builds_failed: int,
        deployments_total: int,
        deployments_successful: int,
        deployments_failed: int,
        rollbacks: int,
    ) -> Dict[str, Any]:
        """
        Build simple deployment evidence using formulas.
        
        Returns risk_score=None when deployments_total=0 (no data).
        None = unavailable, 0 = measured zero risk.
        """
        # Check for insufficient data
        if deployments_total == 0:
            return {
                "deployment_id": deployment_id,
                "risk_score": None,  # None = no data available
                "risk_level": "unknown",
                "risk_factors": ["No deployment history available"],
                "metrics": {
                    "builds_total": builds_total,
                    "builds_passed": builds_passed,
                    "builds_failed": builds_failed,
                    "build_failure_rate": None,
                    "deployments_total": 0,
                    "deployments_successful": 0,
                    "deployments_failed": 0,
                    "deploy_failure_rate": None,
                    "rollbacks": 0,
                }
            }
        
        # DORA change fail rate: deployments that needed immediate intervention. A rollback is usually
        # also counted as a failed deployment, so the larger count is used, not the sum.
        change_fail_rate = max(deployments_failed, rollbacks) / deployments_total * 100
        risk_level = ("LOW" if change_fail_rate <= DORA_2023_HIGH_PERFORMER_PCT
                      else "MEDIUM" if change_fail_rate <= DORA_2023_MEDIUM_PERFORMER_PCT else "HIGH")
        return {
            "deployment_id": deployment_id,
            "risk_score": None,
            "risk_level": risk_level,
            "risk_factors": [] if risk_level == "LOW" else [f"Change fail rate {change_fail_rate:.0f}%"],
            "metrics": {
                "builds_total": builds_total,
                "builds_passed": builds_passed,
                "builds_failed": builds_failed,
                "build_failure_rate": builds_failed / builds_total * 100 if builds_total else None,
                "deployments_total": deployments_total,
                "deployments_successful": deployments_successful,
                "deployments_failed": deployments_failed,
                "deploy_failure_rate": deployments_failed / deployments_total * 100,
                "change_fail_rate": change_fail_rate,
                "rollbacks": rollbacks,
            },
        }

    async def classify_risk(self, risk_score: int) -> str:
        """
        Classify a numeric risk score into a risk level.
        
        Args:
            risk_score: Integer 0-100
        
        Returns:
            Risk level: CRITICAL|HIGH|MEDIUM|LOW
        """
        return await self._classify_risk_level(risk_score)

    async def effective_policy(self, evidence: "CodeQualityEvidence", baseline=None) -> dict:
        """CQ-04: weights, base risk and thresholds analyze_evidence() applies (v1 result unchanged)."""
        from domain.services.risk_config_service import get_risk_config_service
        config = await get_risk_config_service().get_configuration(project_id=evidence.repository_id)
        return {"weights": _risk_weights(config), "base_risk": config.base_risk,
                "thresholds": _plain(getattr(config, "risk_thresholds", None)),
                "baseline": "repository" if baseline else "fallback", "missing_evidence": "not_scored"}

    async def analyze_evidence(
        self,
        evidence: "CodeQualityEvidence",
        baseline: "RepositoryBaseline | None" = None,
    ) -> dict:
        """
        Phase 4 — Compute multi-dimensional risk from a CodeQualityEvidence package.

        NOTE: References to RISK_DIMENSION_WEIGHTS and Z-score system are legacy.
        baseline=None always, so this falls back to threshold-based risk calculation.
        Preserves all existing analyze_pull_request / analyze_sprint methods.

        Args:
            evidence: Normalized CodeQualityEvidence from any language analyzer
            baseline: Optional RepositoryBaseline for Z-score calculation;
                      falls back to default thresholds if None

        Returns:
            {
                "risk_score": int (0-100),
                "risk_level": str,
                "risk_factors": list[str],
                "dimension_scores": dict,
            }
        """
        from domain.services.risk_config_service import get_risk_config_service
        
        # Load configurable weights (DB or fallback to hardcoded)
        config_service = get_risk_config_service()
        config = await config_service.get_configuration(
            project_id=evidence.repository_id
        )
        
        # Extract weights from configuration
        weights = _risk_weights(config)
        BASE_RISK = config.base_risk
        risk_factors: list[str] = []
        dimension_scores: dict = {}

        # ── 1. Size Z-score (alpha) ───────────────────────────────────────────
        z_size = 0.0
        if baseline:
            lines_changed = evidence.lines_added + evidence.lines_deleted
            z_size = await baseline.compute_zscore(
                evidence.repository_id, "lines_changed", lines_changed
            )
        else:
            # Fallback: simple threshold-based score
            lines_changed = evidence.lines_added + evidence.lines_deleted
            z_size = min(3.0, lines_changed / 500.0)

        alpha_score = min(100.0, max(0.0, z_size * 20))
        dimension_scores["size_deviation"] = round(alpha_score, 1)
        if z_size > 2.0:
            risk_factors.append(
                f"PR is {z_size:.1f}x larger than this repo's normal size" if baseline
                else f"Large change ({lines_changed} lines)"
            )

        # ── 2. Hotspot weight (beta) ──────────────────────────────────────────
        hotspot_count = len(evidence.change_context.hot_paths_touched)
        beta_score = min(100.0, hotspot_count * 25.0)
        dimension_scores["hotspot_files"] = round(beta_score, 1)
        if hotspot_count > 0:
            risk_factors.append(
                f"{hotspot_count} historically incident-prone file(s) modified"
            )

        # ── 3. Dependency risk (gamma) ────────────────────────────────────────
        dep_count = len(evidence.security.dependency_vulnerabilities)
        gamma_score = min(100.0, dep_count * 20.0)
        dependency_unmeasured = (evidence.execution_provenance.get("method") == "quality-snapshot-v1"
                                 and not evidence.security.dependency_advisory_provenance)
        dimension_scores["dependency_vulnerabilities"] = None if dependency_unmeasured else round(gamma_score, 1)
        if dep_count > 0:
            risk_factors.append(f"{dep_count} vulnerable dependency/dependencies detected")

        # ── 4. Missing test weight (delta) ────────────────────────────────────
        coverage = evidence.testing.coverage_percentage
        if coverage is None:
            delta_score = 0.0  # unmeasured is reported, never scored
            risk_factors.append("No test coverage data available")
        elif coverage < 60.0:
            delta_score = 100.0
            risk_factors.append(f"Critical test coverage gap: {coverage:.0f}%")
        elif coverage < 80.0:
            delta_score = (80.0 - coverage) / 20.0 * 60.0
            risk_factors.append(f"Test coverage below threshold: {coverage:.0f}%")
        else:
            delta_score = 0.0
        dimension_scores["test_coverage_gap"] = None if coverage is None else round(delta_score, 1)

        # ── 5. Security score (epsilon) ───────────────────────────────────────
        sec = evidence.security
        epsilon_score = min(
            100.0,
            (sec.critical_count * 40.0) +
            (sec.high_count * 15.0) +
            (sec.medium_count * 5.0)
        )
        dimension_scores["security_findings"] = round(epsilon_score, 1)
        if sec.critical_count > 0:
            risk_factors.append(f"{sec.critical_count} CRITICAL security finding(s)")
        if sec.hardcoded_secrets:
            risk_factors.append(f"{len(sec.hardcoded_secrets)} hardcoded secret(s) detected")

        # ── 6. Complexity spike (zeta) ────────────────────────────────────────
        avg_complexity = evidence.complexity.average_complexity
        zeta_score = 0.0
        if avg_complexity is not None and avg_complexity > 15:
            zeta_score = min(100.0, (avg_complexity - 15) * 5.0)
            risk_factors.append(
                f"Average cyclomatic complexity is high: {avg_complexity:.1f}"
            )
        dimension_scores["complexity_spike"] = round(zeta_score, 1)

        # ── Special signals ───────────────────────────────────────────────────
        ctx = evidence.change_context
        bonus = 0.0
        if ctx.db_migrations_changed:
            bonus += 15.0
            risk_factors.append("Database migration detected — schema change risk")
        if ctx.public_api_changed:
            bonus += 10.0
            risk_factors.append("Public API change — potential breaking change")
        if ctx.config_files_changed:
            bonus += 5.0

        # ── CI/CD history ─────────────────────────────────────────────────────
        cicd_bonus = 0.0
        if evidence.ci_cd.historical_failure_rate > 0.3:
            cicd_bonus = min(15.0, evidence.ci_cd.historical_failure_rate * 30)
            risk_factors.append(
                f"CI/CD has {evidence.ci_cd.historical_failure_rate*100:.0f}% historical failure rate"
            )

        # ── Weighted final score ──────────────────────────────────────────────
        weighted = (
            weights["alpha_size_zscore"]   * (alpha_score   / 100) +
            weights["beta_hotspot"]        * (beta_score    / 100) +
            weights["gamma_dependency"]    * (gamma_score   / 100) +
            weights["delta_missing_tests"] * (delta_score   / 100) +
            weights["epsilon_security"]    * (epsilon_score / 100) +
            weights["zeta_complexity"]     * (zeta_score    / 100)
        )

        risk_score = int(min(100, max(0, BASE_RISK + weighted + bonus + cicd_bonus)))
        confidence_note = ""
        if evidence.analysis_quality.confidence < 0.7:
            confidence_note = f" (confidence: {evidence.analysis_quality.confidence:.1f})"

        dimensions = [
            {"dimension": dimension, "configured_weight": weights[key], "signal": signal,
             "measured": measured, "contribution": weights[key] * (signal / 100)}
            for dimension, key, signal, measured in (
                ("size_deviation", "alpha_size_zscore", alpha_score, True),
                ("hotspot_files", "beta_hotspot", beta_score, True),
                ("dependency_vulnerabilities", "gamma_dependency", gamma_score, not dependency_unmeasured),
                ("test_coverage_gap", "delta_missing_tests", delta_score, coverage is not None),
                ("security_findings", "epsilon_security", epsilon_score, True),
                ("complexity_spike", "zeta_complexity", zeta_score, avg_complexity is not None),
            )
        ]
        return {
            "risk_score": risk_score,
            "risk_level": await self._classify_risk_level(risk_score, evidence.repository_id),
            "risk_factors": risk_factors,
            "dimension_scores": dimension_scores,
            "confidence_note": confidence_note,
            "explanation": {"base_risk": BASE_RISK, "weighted_points": weighted, "dimensions": dimensions,
                            "change_points": bonus, "ci_points": cicd_bonus,
                            "confidence_points": 0},
        }
