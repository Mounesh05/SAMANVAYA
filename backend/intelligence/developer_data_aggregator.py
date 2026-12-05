"""
Developer Data Aggregator
Collects all data for a specific developer in a given period.
Pure data collection - no analysis, just aggregation.
"""

from typing import Dict, Any, List, Optional
from datetime import datetime, timezone
from integrations.github.client import GitHubClient
from repositories.pr_repository import PRRepository
from repositories.task_repository import TaskRepository
from repositories.sprint_repository import SprintRepository


class DeveloperDataAggregator:
    """
    Aggregates all developer activity data from multiple sources.
    
    This is PURE DATA COLLECTION - no scoring, no analysis.
    Just collect everything the AI needs to evaluate.
    """
    
    def __init__(self, github_token: Optional[str] = None):
        self.github_client = GitHubClient(token=github_token)
        self.pr_repo = PRRepository()
        self.task_repo = TaskRepository()
        self.sprint_repo = SprintRepository()

    async def collect_scoring_evidence(self, scope, subject):
        """Additive canonical collection; never invokes the lossy legacy/AI pipeline."""
        from intelligence.performance_evidence_collection import collect_local_evidence
        return await collect_local_evidence(scope, subject)
    
    async def aggregate_developer_data(
        self,
        developer_id: str,
        developer_email: str,
        project_id: str,
        period_start: datetime,
        period_end: datetime,
        repo_owner: Optional[str] = None,
        repo_name: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Collect ALL data for a developer in the given period.
        
        Returns comprehensive evidence package with:
        - GitHub commits (with diffs)
        - Pull requests (with conversations)
        - CI/CD logs
        - Tasks and stories
        - Bugs introduced/fixed
        - Sprint contributions
        
        Args:
            developer_id: User ID
            developer_email: GitHub email for commit matching
            project_id: Project ID
            period_start: Start of evaluation period
            period_end: End of evaluation period
            repo_owner: GitHub repo owner (optional)
            repo_name: GitHub repo name (optional)
        
        Returns:
            Complete evidence package (dict)
        """
        
        evidence = {
            "developer_id": developer_id,
            "developer_email": developer_email,
            "project_id": project_id,
            "period": {
                "start": period_start.isoformat(),
                "end": period_end.isoformat(),
            },
            "data_collected_at": datetime.now(timezone.utc).isoformat(),
            
            # Will be populated
            "commits": [],
            "pull_requests": [],
            "ci_cd_logs": [],
            "tasks": [],
            "bugs": [],
            "code_reviews": [],
            "sprint_contributions": [],
            
            # Summary stats
            "summary": {
                "total_commits": 0,
                "total_prs": 0,
                "total_tasks": 0,
                "total_reviews_given": 0,
                "lines_added": 0,
                "lines_deleted": 0,
            }
        }
        
        # Collect from each source
        if repo_owner and repo_name:
            # GitHub data
            commits_data = await self._collect_github_commits(
                repo_owner, repo_name, developer_email, period_start, period_end
            )
            evidence["commits"] = commits_data["commits"]
            evidence["summary"]["total_commits"] = len(commits_data["commits"])
            evidence["summary"]["lines_added"] = commits_data["total_lines_added"]
            evidence["summary"]["lines_deleted"] = commits_data["total_lines_deleted"]
            

        # Pull requests and reviews come from every project the person works on (overall work),
        # attributed by author identity, not "every PR in the repo".
        prs_data = await self._collect_pull_requests(developer_id, period_start, period_end)
        evidence["pull_requests"] = prs_data["prs"]
        evidence["summary"]["total_prs"] = len(prs_data["prs"])
        reviews_data = await self._collect_code_reviews(developer_id, period_start, period_end)
        evidence["code_reviews"] = reviews_data["reviews"]
        evidence["summary"]["total_reviews_given"] = len(reviews_data["reviews"])

        # Project management data
        tasks_data = await self._collect_tasks(
            developer_id, project_id, period_start, period_end
        )
        evidence["tasks"] = tasks_data["tasks"]
        evidence["summary"]["total_tasks"] = len(tasks_data["tasks"])
        
        # Bug data
        bugs_data = await self._collect_bugs(
            developer_id, project_id, period_start, period_end
        )
        evidence["bugs"] = bugs_data
        
        # Sprint contributions
        sprint_data = await self._collect_sprint_contributions(
            developer_id, project_id, period_start, period_end
        )
        evidence["sprint_contributions"] = sprint_data
        
        return evidence
    
    async def _collect_github_commits(
        self,
        owner: str,
        repo: str,
        author_email: str,
        start_date: datetime,
        end_date: datetime
    ) -> Dict[str, Any]:
        """
        Collect commits with full diffs for AI to read.
        
        Returns commits with:
        - Commit message
        - Full diff (actual code changes)
        - Files changed
        - Stats (additions, deletions)
        """
        try:
            # Get commits by author in date range
            commits = await self.github_client.get_commits(
                owner, repo,
                author=author_email,
                since=start_date.isoformat(),
                until=end_date.isoformat()
            )
            
            commits_data = []
            total_lines_added = 0
            total_lines_deleted = 0
            author_token = (author_email or "").strip().lower()

            for commit in commits[:50]:  # Limit to recent 50 commits
                commit_author = commit.get("commit", {}).get("author", {})
                github_author = commit.get("author") or {}
                identities = {
                    str(commit_author.get("email", "")).lower(),
                    str(commit_author.get("name", "")).lower(),
                    str(github_author.get("login", "")).lower(),
                }
                if not author_token or author_token not in identities:  # no identity, no attribution
                    continue
                sha = commit["sha"]
                
                # Get full commit details with diff
                commit_detail = await self.github_client.get_commit(owner, repo, sha)
                
                # Extract diff
                files_changed = []
                for file in commit_detail.get("files", []):
                    files_changed.append({
                        "filename": file["filename"],
                        "status": file["status"],
                        "additions": file["additions"],
                        "deletions": file["deletions"],
                        "patch": file.get("patch", ""),  # The actual diff!
                    })
                    total_lines_added += file["additions"]
                    total_lines_deleted += file["deletions"]
                
                commits_data.append({
                    "sha": sha,
                    "message": commit["commit"]["message"],
                    "author": commit["commit"]["author"]["name"],
                    "co_authors": self._extract_co_authors(
                        commit["commit"]["message"]
                    ),
                    "date": commit["commit"]["author"]["date"],
                    "files_changed": files_changed,
                    "stats": commit_detail["stats"],
                })
            
            return {
                "commits": commits_data,
                "total_lines_added": total_lines_added,
                "total_lines_deleted": total_lines_deleted
            }
            
        except Exception as e:
            print(f"Error collecting commits: {e}")
            return {"commits": [], "total_lines_added": 0, "total_lines_deleted": 0}

    @staticmethod
    def _extract_co_authors(message: str) -> List[str]:
        """Extract Git's standard Co-authored-by trailers for attribution."""
        co_authors = []
        for line in (message or "").splitlines():
            if line.lower().startswith("co-authored-by:"):
                co_authors.append(line.split(":", 1)[1].strip())
        return co_authors
    
    @staticmethod
    def _in_period(pr: dict, start: str, end: str) -> bool:
        """Merged PRs count when merged; others when opened. Half-open [start, end)."""
        when = pr.get("merged_at") or pr.get("created_at") or ""
        return isinstance(when, str) and start <= when < end

    async def _collect_pull_requests(self, developer_id: str, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """PRs this person authored in the period, across their projects and organisation."""
        start, end = start_date.isoformat(), end_date.isoformat()
        try:
            prs = await self.pr_repo.find_by_employee(developer_id)
        except Exception as e:
            print(f"Error collecting PRs: {e}")
            return {"prs": []}
        return {"prs": [{
            "number": pr.get("pr_number"),
            "repo_id": pr.get("repo_id"),
            "title": pr.get("title"),
            "description": pr.get("description", ""),
            "state": pr.get("status"),
            "created_at": pr.get("created_at"),
            "merged_at": pr.get("merged_at"),
            "files_changed": pr.get("files_changed_count", 0),
            "lines_added": pr.get("lines_added", 0),
            "lines_deleted": pr.get("lines_deleted", 0),
        } for pr in prs if self._in_period(pr, start, end)]}

    async def _collect_code_reviews(self, developer_id: str, start_date: datetime, end_date: datetime,
                                    max_prs: int = 100) -> Dict[str, Any]:
        """Reviews this person submitted in the period on teammates' PRs.

        Matched by the person's GitHub login only: an empty or partial identity never matches anyone.
        """
        from core.database import col
        person = await col("users").find_one({"employee_id": developer_id}, {"_id": 0}) or {}
        login = str(person.get("github_username") or "").strip().lower()
        if not login:
            return {"reviews": []}
        start, end = start_date.isoformat(), end_date.isoformat()
        reviews = []
        try:
            prs = await self.pr_repo.find_for_member(person)
        except Exception as e:
            print(f"Error collecting reviews: {e}")
            return {"reviews": []}
        # Only PRs open at some point in the period can carry a review submitted in it.
        candidates = [pr for pr in prs if "/" in str(pr.get("repo_id") or "") and pr.get("pr_number")
                      and str(pr.get("author_login") or "").lower() != login
                      and str(pr.get("created_at") or "") < end
                      and (pr.get("status") == "open" or str(pr.get("merged_at") or pr.get("closed_at") or end) >= start)]
        # shortcut: GitHub is asked about at most max_prs PRs per evaluation; store reviews at sync time if teams outgrow it.
        for pr in candidates[:max_prs]:
            owner, repo = pr["repo_id"].split("/", 1)
            try:
                github_reviews = await self.github_client.get_pr_reviews(owner, repo, pr["pr_number"])
            except Exception as exc:
                print(f"Unable to collect reviews for PR {pr['pr_number']}: {exc}")
                continue
            for review in github_reviews:
                author = review.get("user") or {}
                submitted = str(review.get("submitted_at") or "")
                if str(author.get("login") or "").lower() != login or not (start <= submitted < end):
                    continue
                reviews.append({"pr_number": pr["pr_number"], "repo_id": pr["repo_id"], "review_id": review.get("id"),
                                "state": review.get("state"), "submitted_at": submitted,
                                "body": review.get("body", ""), "reviewer": author.get("login")})
        return {"reviews": reviews}

    async def _collect_tasks(
        self,
        developer_id: str,
        project_id: str,
        start_date: datetime,
        end_date: datetime
    ) -> Dict[str, Any]:
        """
        Collect tasks completed by developer.
        
        Returns tasks with:
        - Task description
        - Story points
        - Completion status
        - Time taken
        """
        try:
            tasks = await self.task_repo.find_by_assignee_and_date(
                developer_id, start_date, end_date
            )
            
            tasks_data = []
            for task in tasks:
                tasks_data.append({
                    "id": task.get("id"),
                    "title": task.get("title"),
                    "description": task.get("description", ""),
                    "status": task.get("status"),
                    "story_points": task.get("story_points", 0),
                    "priority": task.get("priority", "medium"),
                    "created_at": task.get("created_at"),
                    "completed_at": task.get("completed_at"),
                    "time_spent_hours": task.get("time_spent_hours", 0),
                })
            
            return {"tasks": tasks_data}
            
        except Exception as e:
            print(f"Error collecting tasks: {e}")
            return {"tasks": []}
    
    async def _collect_bugs(
        self,
        developer_id: str,
        project_id: str,
        start_date: datetime,
        end_date: datetime
    ) -> Dict[str, Any]:
        """
        Collect bugs introduced and fixed by developer.
        
        Returns:
        - Bugs introduced (found to be caused by this developer)
        - Bugs fixed (resolved by this developer)
        """
        try:
            tasks = await self.task_repo.find_by_assignee_and_date(
                developer_id, start_date, end_date
            )
            bug_tasks = [
                task for task in tasks
                if str(task.get("type", "")).lower() == "bug"
            ]
            bugs_fixed = [
                {
                    "id": task.get("id"),
                    "title": task.get("title"),
                    "priority": task.get("priority", "medium"),
                    "completed_at": task.get("completed_at"),
                }
                for task in bug_tasks
                if str(task.get("status", "")).lower()
                in {"done", "completed", "closed", "resolved"}
            ]
            # Causal attribution of introduced bugs requires an issue or
            # incident link; never infer it from ordinary task activity.
            bugs_introduced = []
            
            return {
                "bugs_introduced": bugs_introduced,
                "bugs_fixed": bugs_fixed,
                "bugs_introduced_count": len(bugs_introduced),
                "bugs_fixed_count": len(bugs_fixed),
                "bug_tracking_available": True,
            }
            
        except Exception as e:
            print(f"Error collecting bugs: {e}")
            return {
                "bugs_introduced": [],
                "bugs_fixed": [],
                "bugs_introduced_count": 0,
                "bugs_fixed_count": 0,
                "bug_tracking_available": False,
            }
    
    async def _collect_sprint_contributions(
        self,
        developer_id: str,
        project_id: str,
        start_date: datetime,
        end_date: datetime
    ) -> Dict[str, Any]:
        """
        Collect sprint-level contributions.
        
        Returns:
        - Sprints participated in
        - Story points completed
        - Tasks completed
        """
        try:
            sprints = await self.sprint_repo.find_by_date_range(
                project_id, start_date, end_date
            )
            
            sprint_data = []
            for sprint in sprints:
                # Get developer's tasks in this sprint
                sprint_tasks = await self.task_repo.find_by_sprint_and_assignee(
                    sprint.get("id"), developer_id
                )
                
                completed_tasks = [t for t in sprint_tasks if t.get("status") == "completed"]
                total_points = sum(t.get("story_points", 0) for t in completed_tasks)
                
                sprint_data.append({
                    "sprint_id": sprint.get("id"),
                    "sprint_name": sprint.get("name"),
                    "tasks_assigned": len(sprint_tasks),
                    "tasks_completed": len(completed_tasks),
                    "story_points_completed": total_points,
                })
            
            return {
                "sprints": sprint_data,
                "total_sprints": len(sprint_data),
            }
            
        except Exception as e:
            print(f"Error collecting sprint contributions: {e}")
            return {"sprints": [], "total_sprints": 0}
