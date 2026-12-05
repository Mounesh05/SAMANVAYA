"""
Developer Performance Service
Orchestrates the complete performance evaluation process:
1. Data aggregation
2. Advisory AI explanation
3. Optional role feedback collection
4. Deterministic contribution-credit calculation
5. Trend analysis
"""

from typing import Dict, Any, Optional, List
from datetime import datetime
import logging
from fastapi import HTTPException
from intelligence.developer_data_aggregator import DeveloperDataAggregator
from agents.performance_agent import PerformanceEvaluationAgent
from domain.models.developer_performance import (
    DeveloperPerformance,
    DeveloperPerformanceCreate,
    RoleEvaluation
)
from repositories.performance_repository import PerformanceRepository
from domain.models.performance_scoring import legacy_metadata_for_record

logger = logging.getLogger(__name__)


class PerformanceService:
    """
    Main service for developer performance evaluation.
    
    Orchestrates:
    - Data collection from multiple sources
    - Evidence aggregation
    - Advisory AI explanation
    - Deterministic contribution-credit calculation
    - Optional human feedback and grading
    - Trend analysis
    """
    
    def __init__(self, github_token: Optional[str] = None):
        self.data_aggregator = DeveloperDataAggregator(github_token)
        self.evaluation_agent = PerformanceEvaluationAgent()
        self.performance_repo = PerformanceRepository()

    @property
    def repository(self) -> PerformanceRepository:
        return self.performance_repo

    @staticmethod
    async def authorize_evidence(request, actor):
        """Resolve current-account and exact scope checks without collecting data."""
        import re
        from fastapi import HTTPException
        from core.database import col
        from core.permissions import Permission, get_user_permissions
        from domain.models.performance_evidence import EvidencePreviewRequest, EvidenceScope

        request = EvidencePreviewRequest.model_validate(request)
        projection = {"_id": 0, "employee_id": 1, "role": 1, "org_id": 1, "is_active": 1,
                      "project_ids": 1, "team_id": 1, "github_username": 1}
        current = await col("users").find_one({"employee_id": actor.get("employee_id")}, projection)
        engineering_roles = {"DEVELOPER", "QA", "DEVOPS", "LEAD", "PM"}
        if (not current or current.get("is_active") is not True or current.get("role") not in engineering_roles
                or not current.get("org_id") or Permission.VIEW_AI_EVALUATION not in get_user_permissions(current["role"], False)):
            raise HTTPException(403, "Current account is not permitted to inspect engineering evidence")
        project = await col("projects").find_one({"id": request.project_id, "org_id": current["org_id"]},
            {"_id": 0, "id": 1, "org_id": 1, "team_id": 1})
        subject = await col("users").find_one({"employee_id": request.employee_id, "org_id": current["org_id"]}, projection)
        if not project or not subject:
            raise HTTPException(403, "Evidence scope is unavailable or unauthorized")

        def assigned(account):
            projects = account.get("project_ids")
            return ((isinstance(projects, list) and request.project_id in projects)
                    or bool(account.get("team_id") and account.get("team_id") == project.get("team_id")))

        if (not assigned(current) or not assigned(subject) or subject.get("role") not in engineering_roles
                or (current["employee_id"] != subject["employee_id"] and current["role"] not in {"LEAD", "PM"})):
            raise HTTPException(403, "Evidence scope is unavailable or unauthorized")
        config_unavailable = False
        try:
            configs = await col("github_project_configs").find({"project_id": request.project_id,
                "$or": [{"org_id": current["org_id"]}, {"org_id": {"$exists": False}}]},
                {"_id": 0, "repository_owner": 1, "repository_name": 1}).limit(3).to_list(3)
        except Exception:
            configs, config_unavailable = [], True
        repositories = {f"{c.get('repository_owner', '')}/{c.get('repository_name', '')}" for c in configs}
        repository = next(iter(repositories)) if len(repositories) == 1 and len(configs) < 3 else None
        if repository and not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}", repository):
            repository = None
        scope = EvidenceScope(organization_id=current["org_id"], employee_id=subject["employee_id"],
            project_id=request.project_id, repository=repository,
            repository_mapping_status="UNAVAILABLE" if config_unavailable else "AVAILABLE" if repository
                else "AMBIGUOUS" if configs else "MISSING",
            period_start=request.period_start, period_end=request.period_end)
        return scope, subject, current

    @staticmethod
    async def inspect_evidence(request, actor):
        from datetime import timezone
        from domain.models.performance_evidence import EvidencePreview
        from domain.services.period_evidence import validated_period_manifest
        from intelligence.performance_evidence import evidence_digest

        scope, subject, _ = await PerformanceService.authorize_evidence(request, actor)
        candidates, connectors = await DeveloperDataAggregator().collect_scoring_evidence(scope, subject)
        snapshot = validated_period_manifest(scope, candidates, captured_at=datetime.now(timezone.utc), connectors=connectors)
        return EvidencePreview(snapshot=snapshot, digest=evidence_digest(snapshot))

    async def evaluate_developer(
        self,
        request: DeveloperPerformanceCreate,
        developer_name: str,
        developer_email: str,
        repo_owner: Optional[str] = None,
        repo_name: Optional[str] = None,
        evaluated_by: str = "system",
        org_id: Optional[str] = None,
        explain: bool = True,
    ) -> DeveloperPerformance:
        """Deterministic contribution credit for the period, saved per developer and period.

        The AI only explains the credit in words; no model output enters the score.
        explain=False skips that model call (automatic refreshes).
        """
        from domain.models.developer_performance import AIEvaluation, PerformanceBreakdown
        from intelligence.contribution_credit import calculate_contribution_credit, combine_evidence_and_reviews

        data = await self.data_aggregator.aggregate_developer_data(
            developer_id=request.developer_id, developer_email=developer_email, project_id=request.project_id,
            period_start=request.period_start, period_end=request.period_end, repo_owner=repo_owner, repo_name=repo_name)
        from domain.services.feedback_assignment_service import human_score
        reviewed, _ = await human_score(org_id, request.developer_id, request.period_label)
        credit = combine_evidence_and_reviews(calculate_contribution_credit(data), human_score=reviewed)
        explanation = await self.evaluation_agent.explain_credit(credit) if explain else None
        ai_evaluation = AIEvaluation(
            score=0, breakdown=PerformanceBreakdown(code_quality=0, delivery=0, collaboration=0, reliability=0,
                                                    engineering_impact=0, engineering_judgment=0),
            strengths=(explanation or {}).get("strengths", []), weaknesses=(explanation or {}).get("weaknesses", []),
            recommendations=(explanation or {}).get("recommendations", []),
            reasoning=(explanation or {}).get("summary") or (
                "AI explanation unavailable; credit is evidence-only." if explain
                else "Recalculated automatically when a task was completed; run an evaluation for a written explanation."),
            confidence=credit["confidence"],
            data_quality={"ai_evaluation_failed": explain and explanation is None, "advisory_text_only": True})
        days = (request.period_end - request.period_start).days
        confidence_level, confidence_reason = self.evaluation_agent.calculate_confidence_level(data, days)
        score = credit["score"]
        previous = await self.performance_repo.get_previous_performance(request.developer_id, request.period_start)
        sufficient = credit["status"] == "scored"
        comparable = sufficient and bool(previous) and previous.get("final_score") is not None and (
            (previous.get("contribution_credit") or {}).get("methodology_version") == credit["methodology_version"])
        # A score from an older method is not a baseline: no change or trend against it.
        change = score - previous["final_score"] if comparable else None
        existing = await self.performance_repo.get_by_developer_and_period(request.developer_id, request.period_label)
        history = list((existing or {}).get("credit_history") or [])
        history.append({"score": score, "methodology_version": credit["methodology_version"],
                        "recorded_at": datetime.utcnow().isoformat(),
                        "reason": "recalculated" if existing else "evaluation_created"})
        performance = DeveloperPerformance(
            developer_id=request.developer_id, developer_name=developer_name, project_id=request.project_id,
            period_type=request.period_type, period_start=request.period_start, period_end=request.period_end,
            period_label=request.period_label, ai_evaluation=ai_evaluation,
            role_evaluation=RoleEvaluation(average_score=reviewed or 0, contribution=(reviewed or 0) / 10),
            contribution_credit=credit, credit_history=history, final_score=score,
            grade=self.evaluation_agent.determine_grade(score) if sufficient else "N/A",
            previous_score=previous.get("final_score") if previous else None, score_change=change,
            trend=None if change is None else "improving" if change > 5 else "declining" if change < -5 else "stable",
            confidence_level=confidence_level, confidence_reason=confidence_reason,
            data_points={"commits": data["summary"]["total_commits"], "prs": data["summary"]["total_prs"],
                         "tasks": data["summary"]["total_tasks"], "days": days},
            evaluated_by=evaluated_by)
        if existing:
            performance.id = str(existing["_id"])
            await self.performance_repo.update(performance.id, performance.model_dump(exclude={"id"}))
        else:
            performance.id = await self.performance_repo.create(performance.model_dump(exclude={"id"}))
        return performance

    async def add_role_feedback(
        self,
        performance_id: str,
        role: str,
        feedback: Dict[str, Any]
    ) -> DeveloperPerformance:
        """Legacy feedback cannot mutate numerical or historical assessments."""
        from domain.services.performance_human_service import HumanScoringPending
        raise HumanScoringPending(ceo=role.lower() == "ceo")

    @staticmethod
    def compose_human_reviews(policy, reviews, engineering=None):
        from intelligence.performance_human import aggregate_human_reviews
        return aggregate_human_reviews(policy, reviews, engineering)

    def _calculate_role_scores(self, role_eval: RoleEvaluation):
        """Legacy fields have no approved anchors, assignments or completeness policy."""
        result = self.compose_human_reviews(None, ())
        return {"average": result.calculation.human_score, "contribution": None, "role_count": 0}
    
    async def get_developer_performance(
        self,
        developer_id: str,
        period_label: Optional[str] = None
    ) -> Optional[DeveloperPerformance]:
        """
        Get performance evaluation for a developer.
        
        Args:
            developer_id: Developer's user ID
            period_label: Specific period (optional, returns latest if not specified)
        
        Returns:
            DeveloperPerformance or None
        """
        if period_label:
            data = await self.performance_repo.get_by_developer_and_period(
                developer_id, period_label
            )
        else:
            data = await self.performance_repo.get_latest_by_developer(developer_id)
        
        if data:
            return DeveloperPerformance(**data)
        return None
    
    async def get_performance_trend(
        self,
        developer_id: str,
        limit: int = 10
    ) -> List[Dict[str, Any]]:
        """
        Get historical performance trend for a developer.
        
        Args:
            developer_id: Developer's user ID
            limit: Number of periods to return
        
        Returns:
            List of performance records ordered by date
        """
        performances = await self.performance_repo.get_by_developer(
            developer_id, limit=limit
        )
        
        trend_data = []
        for perf_data in performances:
            trend_data.append({
                "period_label": perf_data.get("period_label"),
                "period_start": perf_data.get("period_start"),
                "final_score": perf_data.get("final_score"),
                "grade": perf_data.get("grade"),
                "ai_score": perf_data.get("ai_evaluation", {}).get("score", 0),
                "role_score": perf_data.get("role_evaluation", {}).get("contribution", 0),
                "scoring": legacy_metadata_for_record(perf_data).model_dump(mode="json"),
            })
        
        return trend_data
    
    async def get_team_performance(
        self,
        project_id: str,
        period_label: str
    ) -> List[Dict[str, Any]]:
        """
        Get performance summary for all developers in a project.
        
        Args:
            project_id: Project ID
            period_label: Period to get data for
        
        Returns:
            List of developer performance summaries
        """
        performances = await self.performance_repo.get_by_project_and_period(
            project_id, period_label
        )
        
        team_data = []
        for perf_data in performances:
            team_data.append({
                "developer_id": perf_data.get("developer_id"),
                "developer_name": perf_data.get("developer_name"),
                "final_score": perf_data.get("final_score"),
                "grade": perf_data.get("grade"),
                "trend": perf_data.get("trend"),
                "created_at": perf_data.get("created_at"),  # Add this for last_evaluated
                "strengths": perf_data.get("ai_evaluation", {}).get("strengths", []),
                "weaknesses": perf_data.get("ai_evaluation", {}).get("weaknesses", []),
                "scoring": legacy_metadata_for_record(perf_data).model_dump(mode="json"),
            })
        
        # Sort by score descending
        team_data.sort(key=lambda x: x['final_score'], reverse=True)
        
        return team_data


EVALUATED_ROLES = {"DEVELOPER", "LEAD", "QA", "DEVOPS"}


def quarter_bounds(period: str):
    try:
        year, quarter = (int(part) for part in period.split("-Q"))
        if not 1 <= quarter <= 4:
            raise ValueError
    except ValueError:
        raise HTTPException(422, "Period must look like 2026-Q3")
    start = datetime(year, quarter * 3 - 2, 1)
    end = datetime(year + quarter // 4, quarter * 3 % 12 + 1, 1)
    return start, end


def current_quarter(now: Optional[datetime] = None) -> str:
    now = now or datetime.utcnow()
    return f"{now.year}-Q{(now.month - 1) // 3 + 1}"


async def evaluate_for_period(org_id: str, developer_id: str, period: str, period_type: str, evaluated_by: str,
                              explain: bool = True):
    """Evaluate one engineer in an organisation against a real project they belong to."""
    from core.database import col
    from domain.models.developer_performance import DeveloperPerformanceCreate
    from domain.services.performance_human_service import _assigned
    target = await col("users").find_one({"employee_id": developer_id, "org_id": org_id}, {"_id": 0})
    if not target or target.get("is_active") is False:
        raise HTTPException(404, "Employee not found in your organisation")
    if str(target.get("role", "")).upper() not in EVALUATED_ROLES:
        raise HTTPException(400, f"Cannot evaluate {developer_id}: performance evaluations only apply to engineering contributors.")
    projects = await col("projects").find({"org_id": org_id}, {"_id": 0, "id": 1, "team_id": 1}).to_list(1000)
    project = next((p for p in projects if _assigned(target, p)), None)
    if not project:
        raise HTTPException(409, f"{developer_id} is not assigned to any project, so there is no evidence to evaluate.")
    period_start, period_end = quarter_bounds(period)
    return await PerformanceService().evaluate_developer(
        request=DeveloperPerformanceCreate(developer_id=developer_id, project_id=project["id"], period_type=period_type,
                                           period_start=period_start, period_end=period_end, period_label=period),
        developer_name=target.get("name") or developer_id, developer_email=target.get("email") or "",
        evaluated_by=evaluated_by, org_id=org_id, explain=explain)


_REFRESHING: set = set()  # employees being recomputed now
_STALE: set = set()       # employees whose evidence changed during that run


async def refresh_score_after_done(employee_id: Optional[str]) -> None:
    """A task reached Done: recompute the assignee's current-quarter credit, without the AI explanation call.
    Completions arriving mid-run coalesce into one more run. Best effort, never raises.
    shortcut: per-process and lost on restart (the next Done or a manual evaluation recomputes);
    use a durable job queue when running several API workers."""
    if employee_id in _REFRESHING:
        _STALE.add(employee_id)
        return
    _REFRESHING.add(employee_id)
    try:
        while True:
            _STALE.discard(employee_id)
            await _refresh_once(employee_id)
            if employee_id not in _STALE:
                return
    finally:
        _REFRESHING.discard(employee_id)


async def _refresh_once(employee_id: Optional[str]) -> None:
    from core.database import col
    try:
        user = await col("users").find_one({"employee_id": employee_id}, {"_id": 0, "org_id": 1, "role": 1})
        if not user or not user.get("org_id") or str(user.get("role", "")).upper() not in EVALUATED_ROLES:
            return
        await evaluate_for_period(user["org_id"], employee_id, current_quarter(), "quarter", "system:task-done",
                                  explain=False)
    except Exception:
        logger.exception("Score refresh after task completion failed for %s", employee_id)
