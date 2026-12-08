"""
GitHubSyncService - Data synchronization and persistence.

Responsibilities:
- Normalize GitHub data to Samanvaya format
- Store/update PRs in database
- Save AI runs
- Orchestrate API, Analysis, and DB operations
"""

import logging
from typing import Optional, List, Dict, Any

from integrations.github.normalizer import GitHubNormalizer
from repositories.pr_repository import PRRepository
from repositories.ai_run_repository import AIRunRepository
from domain.models.ai_run import AIRun
from domain.services.github_api_service import GitHubAPIService
from domain.services.github_analysis_service import GitHubAnalysisService
from domain.services.task_progress_service import apply_task_progress

logger = logging.getLogger(__name__)


class GitHubSyncService:
    """Orchestrates PR synchronization from GitHub to Samanvaya."""

    def __init__(self, github_token: Optional[str] = None):
        """
        Initialize sync service.
        
        Args:
            github_token: GitHub PAT (uses config if not provided)
        """
        self.api_service = GitHubAPIService(github_token=github_token)
        self.analysis_service = GitHubAnalysisService()
        self.normalizer = GitHubNormalizer()
        self.pr_repo = PRRepository()
        self.ai_run_repo = AIRunRepository()

    async def sync_pull_request(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        project_id: str,
        use_ai: bool = True,
        use_deep_analysis: bool = False,
        triggered_by: str = "system",
        actor: Optional[dict] = None,
        retry_quality_run_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Fetch PR from GitHub, analyze, and store in database.
        
        This is the main orchestration method that coordinates:
        1. Fetching data from GitHub API
        2. Normalizing data
        3. Running analysis (risk + optional AI)
        4. Storing in database
        
        Args:
            owner: Repository owner
            repo: Repository name
            pr_number: PR number
            project_id: Samanvaya project ID
            use_ai: Whether to invoke AI agent for analysis
            use_deep_analysis: Whether to run comprehensive deep analysis
            triggered_by: User who triggered the sync
        
        Returns:
            Complete PR data with risk analysis and optional AI insights
        """
        # Step 1: Fetch from GitHub API
        github_data = await self.api_service.fetch_pull_request_data(
            owner, repo, pr_number
        )
        
        github_pr = github_data["pr"]
        files = github_data["files"]
        commits = github_data["commits"]
        check_runs = github_data["check_runs"]
        
        # Step 2: Normalize data
        repo_id = f"{owner}/{repo}"
        normalized_pr = self.normalizer.normalize_pull_request(
            github_pr, project_id, repo_id
        )
        
        file_stats = self.normalizer.normalize_pr_files(files)
        ci_data = self.normalizer.normalize_ci_evidence(check_runs, github_data.get("actions_ci"))
        
        # Update PR with file stats and CI status
        normalized_pr.update({
            "base_sha": github_pr.get("base", {}).get("sha"),
            "files_changed_count": file_stats["files_changed"],
            "ci_status": ci_data["ci_status"],
            "failing_checks": ci_data.get("failing_checks", []),
            "ci_evidence_status": ci_data.get("ci_evidence_status", "available"),
            "ci_unavailable_reason": ci_data.get("ci_unavailable_reason"),
            "github_actions_ci": ci_data.get("github_actions_ci"),
            "ci_scope": ci_data.get("ci_scope", "checks_api"),
            "non_actions_checks": ci_data.get("non_actions_checks"),
        })
        
        # Step 3: Analyze risk
        risk_evidence = await self.analysis_service.analyze_risk(
            pr_id=normalized_pr["id"],
            files_changed=file_stats["review_files"],
            lines_added=file_stats["review_lines_added"],
            lines_deleted=file_stats["review_lines_deleted"],
            changed_files=file_stats["changed_files"],
            commit_count=len(commits),
            ci_status=ci_data["ci_status"],
            files_truncated=(github_pr.get("changed_files") or 0) > len(files),
        )
        
        # Add risk analysis to PR
        normalized_pr.update({
            "risk_score": risk_evidence["risk_score"],
            "risk_level": risk_evidence["risk_level"],
            "risk_factors": risk_evidence.get("risk_factors", []),
            "merge_gate": risk_evidence.get("merge_gate"),
            "missing_evidence": risk_evidence.get("missing_evidence", []),
        })
        
        # Step 4: Store PR in database
        async def validate_current():
            latest = await self.api_service.client.get_pull_request(owner, repo, pr_number)
            return (latest.get("head", {}).get("sha") == github_pr.get("head", {}).get("sha")
                    and latest.get("base", {}).get("sha") == github_pr.get("base", {}).get("sha")
                    and latest.get("state") == github_pr.get("state")
                    and latest.get("merged_at") == github_pr.get("merged_at")
                    and (normalized_pr["status"] != "merged" or
                         latest.get("merge_commit_sha") == normalized_pr["merge_commit_sha"]))
        normalized_pr, current_revision = await self.pr_repo.store_revision(normalized_pr,
            validate_current=validate_current if github_pr.get("base", {}).get("sha") else None)
        # A superseded sync must never advance the task it used to reference.
        task_progress = (await apply_task_progress(project_id, github_pr, github_data.get("reviews"))
                         if current_revision else [])
        if not current_revision:
            return {"pr": normalized_pr, "file_stats": {}, "ci_data": {}, "commit_count": None,
                    "task_progress": task_progress,
                    "risk_analysis": {"risk_score": normalized_pr.get("risk_score"), "risk_level": normalized_pr.get("risk_level", "unknown"),
                                      "analysis_status": "superseded"},
                    "ai_analysis": None, "ai_run_id": None, "code_quality_report": None,
                    "discovery_run_id": None, "function_discovery": None, "algorithm_intelligence": None,
                    "revision_superseded": True}
        # Queue before optional model analysis. Security/quality risk gates and
        # Ollama availability cannot suppress deterministic algorithm findings.
        algorithm_intelligence = None
        if current_revision and github_pr.get("base", {}).get("sha") and github_pr.get("head", {}).get("sha"):
            try:
                from domain.services.pr_algorithm_intelligence_service import PRAlgorithmIntelligenceService
                algorithm_intelligence = await PRAlgorithmIntelligenceService(self.api_service).enqueue(
                    project_id, repo_id, github_pr, files, normalized_pr["id"])
            except Exception:
                logger.exception("Automatic algorithm analysis could not be queued")
                algorithm_intelligence = {"status": "unsupported", "reason": "Exact authorized repository mapping or analysis persistence is unavailable"}
        
        # Step 5: Optional AI Analysis
        # Static function discovery runs for every PR sync, independently of AI.
        # Only exact-revision file contents are inspected; code is never executed.
        discovery_run_id = None
        function_discovery = None
        sources = {}
        diagnostics = []
        quality_comparison = None
        head_evidence = None
        try:
            if github_pr.get("base", {}).get("sha") and github_pr.get("head", {}).get("sha"):
                from core.database import col
                from domain.services.pr_quality_comparison import compare_revisions
                from intelligence.evidence.function_purpose import FunctionDiscovery
                comparison, head_evidence = await compare_revisions(
                    self.api_service, project_id, owner, repo, github_pr, files, triggered_by, retry_of=retry_quality_run_id)
                discovery_run_id = comparison["child_run_ids"]["head"]
                quality_comparison = {k: comparison.get(k) for k in (
                    "run_id", "status", "child_run_ids", "quality_analysis_status", "quality_comparison")}
                await col("pull_requests").update_one(
                    {"id": normalized_pr["id"], "project_id": project_id, "head_sha": github_pr["head"]["sha"],
                     "base_sha": github_pr["base"]["sha"]}, {"$set": {"quality_comparison_run_id": comparison["run_id"]}})
                snapshot = await col("code_quality_runs").find_one(
                    {"run_id": discovery_run_id, "repository_id": project_id}, {"function_discovery": 1})
                if snapshot and snapshot.get("function_discovery"):
                    function_discovery = FunctionDiscovery.model_validate(snapshot["function_discovery"])
            else:
                from domain.services.code_quality_service import CodeQualityService
                from repositories.code_quality_repository import CodeQualityRepository
                sources, diagnostics = await self.api_service.fetch_analysis_sources(
                    owner, repo, files, github_pr.get("head", {}).get("sha"), include_context=True,
                )
                function_discovery = await CodeQualityService().discover_functions(
                    file_stats["changed_files"], {
                        "project_id": project_id, "commit_sha": github_pr.get("head", {}).get("sha"),
                        "source_files": sources, "source_diagnostics": diagnostics,
                    },
                )
                discovery_run_id = await CodeQualityRepository().save_discovery(
                    project_id, function_discovery, pr_number, triggered_by,
                )
        except Exception:
            if retry_quality_run_id:
                raise
            quality_comparison = {"status": "failed", "reason": "PR quality comparison could not complete"}
            logger.exception("Static function snapshot unavailable for PR sync")

        ai_analysis = None
        ai_run_id = None
        code_quality_report = None
        engine_results = None
        
        if use_ai:
            from domain.services.internal_agent_adapter import GitHubAutomation
            pr_data = {
                "pr_id": normalized_pr["id"],
                "title": github_pr.get("title", ""),
                "author": github_pr.get("user", {}).get("login", ""),
                "pr_number": pr_number,
                "repo": f"{owner}/{repo}",
                "project_id": project_id,
                "commit_sha": github_pr.get("head", {}).get("sha"),
                "changed_files": [f["filename"] for f in files],
                "source_files": sources,
                "source_diagnostics": diagnostics,
            }
            if head_evidence is not None:
                pr_data["analyzed_head_evidence"] = head_evidence
            if function_discovery is not None:
                pr_data["observed_discovery"] = function_discovery
            
            analysis_result = await self.analysis_service.analyze_with_ai(
                pr_data=pr_data,
                risk_evidence=risk_evidence,
                use_deep_analysis=use_deep_analysis,
                triggered_by=triggered_by,
                authorization=actor if actor is not None else GitHubAutomation(project_id, repo_id, pr_data.get("commit_sha")),
            )
            
            ai_analysis = analysis_result.get("ai_analysis")
            code_quality_report = analysis_result.get("code_quality_report")
            engine_results = analysis_result.get("engine_results_v1")
            ai_run_data = analysis_result.get("ai_run_data")
            
            # Save AI run to database if data available
            if ai_run_data:
                ai_run = AIRun(**ai_run_data)
                ai_run_id = await self.ai_run_repo.create(ai_run)
        
        return {
            "pr": normalized_pr,
            "file_stats": file_stats,
            "risk_analysis": risk_evidence,
            "ai_analysis": ai_analysis,
            "ai_run_id": ai_run_id,
            "code_quality_report": code_quality_report.dict() if code_quality_report else None,
            "engine_results_v1": engine_results,
            "ci_data": ci_data,
            "commit_count": len(commits),
            "discovery_run_id": discovery_run_id,
            "function_discovery": function_discovery.model_dump(mode="json") if function_discovery else None,
            "algorithm_intelligence": algorithm_intelligence,
            "quality_comparison": quality_comparison,
            "revision_superseded": not current_revision,
            "task_progress": task_progress,
        }

    async def sync_repository_prs(
        self,
        owner: str,
        repo: str,
        project_id: str,
        state: str = "open",
        limit: int = 10,
        actor: Optional[dict] = None,
    ) -> List[Dict[str, Any]]:
        """
        Sync multiple PRs from a repository.
        
        Args:
            owner: Repository owner
            repo: Repository name
            project_id: Samanvaya project ID
            state: PR state (open|closed|all)
            limit: Max PRs to sync
        
        Returns:
            List of synced PRs with analysis
        """
        # Fetch PRs from GitHub
        github_prs = await self.api_service.list_pull_requests(
            owner, repo, state=state, per_page=limit
        )
        
        synced_prs = []
        
        for github_pr in github_prs[:limit]:
            try:
                result = await self.sync_pull_request(
                    owner, repo, github_pr["number"], project_id,
                    actor=actor, triggered_by=actor.get("email", "unknown") if actor else "system",
                )
                synced_prs.append(result)
            except Exception as e:
                logger.error(f"Failed to sync PR #{github_pr['number']}: {e}")
                synced_prs.append({
                    "pr_number": github_pr["number"],
                    "error": str(e),
                    "status": "failed"
                })
        
        return synced_prs

    async def get_repository_info(
        self, owner: str, repo: str
    ) -> Dict[str, Any]:
        """
        Get repository information from GitHub.
        
        Args:
            owner: Repository owner
            repo: Repository name
        
        Returns:
            Normalized repository data
        """
        github_repo = await self.api_service.get_repository_info(owner, repo)
        return self.normalizer.normalize_repository(github_repo)

    async def list_repositories(
        self, org: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        List GitHub repositories.
        
        Args:
            org: Organization name (user repos if None)
        
        Returns:
            List of normalized repository data
        """
        github_repos = await self.api_service.list_repositories(org)
        return [self.normalizer.normalize_repository(repo) for repo in github_repos]
