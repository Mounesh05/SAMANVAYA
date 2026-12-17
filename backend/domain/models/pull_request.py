"""
Pull Request domain models.
PRs are automatically collected from GitHub and analyzed for risk.
"""

from pydantic import BaseModel
from typing import Optional


class PRCreate(BaseModel):
    """Request model for creating/importing a PR from GitHub."""
    
    pr_number: int
    repo_id: str
    project_id: str
    title: str
    author_id: str
    author_login: str
    branch: str
    base_branch: str = "main"
    description: Optional[str] = None
    head_sha: Optional[str] = None
    updated_at: Optional[str] = None


class PullRequest(PRCreate):
    """Complete PR model with analysis results."""
    
    id: str
    status: str = "open"  # open|merged|closed
    review_status: str = "pending"  # pending|in_review|approved|changes_requested
    ci_status: Optional[str] = None  # pending|passing|failing
    failing_checks: list[str] = []
    # Additive versioned provider observations; never independent test proof.
    ci_evidence_status: Optional[str] = None
    ci_unavailable_reason: Optional[str] = None
    ci_scope: Optional[str] = None
    github_actions_ci: Optional[dict] = None
    non_actions_checks: Optional[dict] = None
    
    # AI-calculated fields (from Layer 5 Intelligence + Layer 6 Agents)
    alignment_score: Optional[int] = None  # 0-100
    risk_score: Optional[int] = None  # Only on PRs synced before the review-priority matrix
    risk_level: Optional[str] = None  # Review priority: LOW|MEDIUM|HIGH|CRITICAL
    risk_factors: list[str] = []
    merge_gate: Optional[str] = None  # blocked|waiting|unverified|passed, from CI only
    missing_evidence: list[str] = []
    
    # GitHub metadata
    files_changed_count: Optional[int] = None
    commit_count: Optional[int] = None
    
    created_at: str = ""
    merged_at: Optional[str] = None
    merge_commit_sha: Optional[str] = None
