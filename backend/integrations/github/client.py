"""
GitHub API client.
Handles authenticated requests to GitHub REST API.
"""

import httpx
import base64
from typing import Dict, Any, Optional, List
from core.config import settings
from nacl.public import PublicKey, SealedBox


class GitHubClient:
    """
    GitHub API client for fetching PR data, commits, and reviews.
    Uses personal access token for authentication.
    """
    
    def __init__(self, token: Optional[str] = None):
        """
        Initialize GitHub client.
        
        Args:
            token: GitHub personal access token (uses config if not provided)
        """
        self.base_url = "https://api.github.com"
        self.headers = {
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "Samanvaya-Backend"
        }
        
        auth_token = token or settings.GITHUB_TOKEN
        if auth_token:
            self.headers["Authorization"] = f"Bearer {auth_token}"
        
        self.timeout = settings.GITHUB_TIMEOUT
    
    async def _make_request(self, method: str, url: str, **kwargs) -> httpx.Response:
        """Make HTTP request with proper redirect handling."""
        async with httpx.AsyncClient(follow_redirects=True) as client:
            response = await client.request(
                method, 
                url, 
                headers=self.headers, 
                timeout=self.timeout,
                **kwargs
            )
            response.raise_for_status()
            return response
    
    async def get_pull_request(self, owner: str, repo: str, pr_number: int) -> Dict[str, Any]:
        """
        Fetch pull request details.
        
        Args:
            owner: Repository owner
            repo: Repository name
            pr_number: PR number
            
        Returns:
            PR data from GitHub API
        """
        url = f"{self.base_url}/repos/{owner}/{repo}/pulls/{pr_number}"
        response = await self._make_request("GET", url)
        return response.json()
    
    async def get_pr_commits(self, owner: str, repo: str, pr_number: int) -> List[Dict[str, Any]]:
        """
        Fetch commits for a pull request.
        
        Args:
            owner: Repository owner
            repo: Repository name
            pr_number: PR number
            
        Returns:
            List of commit data
        """
        url = f"{self.base_url}/repos/{owner}/{repo}/pulls/{pr_number}/commits"
        response = await self._make_request("GET", url)
        return response.json()
    
    async def get_pr_files(self, owner: str, repo: str, pr_number: int) -> List[Dict[str, Any]]:
        """
        Fetch files changed in a pull request.
        
        Args:
            owner: Repository owner
            repo: Repository name
            pr_number: PR number
            
        Returns:
            List of file changes
        """
        url = f"{self.base_url}/repos/{owner}/{repo}/pulls/{pr_number}/files"
        # One bounded page matches the automatic-analysis file budget. PR metadata
        # records whether additional changes exist, instead of implying full coverage.
        response = await self._make_request("GET", url, params={"per_page": 100})
        return response.json()
    
    async def get_pr_reviews(self, owner: str, repo: str, pr_number: int) -> List[Dict[str, Any]]:
        """
        Fetch reviews for a pull request.
        
        Args:
            owner: Repository owner
            repo: Repository name
            pr_number: PR number
            
        Returns:
            List of review data
        """
        url = f"{self.base_url}/repos/{owner}/{repo}/pulls/{pr_number}/reviews"
        response = await self._make_request("GET", url)
        return response.json()
    
    async def get_pr_comments(self, owner: str, repo: str, pr_number: int) -> List[Dict[str, Any]]:
        """
        Fetch review comments for a pull request.
        
        Args:
            owner: Repository owner
            repo: Repository name
            pr_number: PR number
            
        Returns:
            List of review comments
        """
        url = f"{self.base_url}/repos/{owner}/{repo}/pulls/{pr_number}/comments"
        response = await self._make_request("GET", url)
        return response.json()
    
    async def get_commit_details(self, owner: str, repo: str, sha: str) -> Dict[str, Any]:
        """
        Fetch details for a specific commit.
        
        Args:
            owner: Repository owner
            repo: Repository name
            sha: Commit SHA
            
        Returns:
            Commit data
        """
        url = f"{self.base_url}/repos/{owner}/{repo}/commits/{sha}"
        response = await self._make_request("GET", url)
        return response.json()

    async def get_commit(self, owner: str, repo: str, sha: str) -> Dict[str, Any]:
        """Fetch a commit, including its changed files and statistics."""
        return await self.get_commit_details(owner, repo, sha)

    async def get_commits(
        self,
        owner: str,
        repo: str,
        author: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        per_page: int = 100,
    ) -> List[Dict[str, Any]]:
        """List repository commits within an optional date range."""
        url = f"{self.base_url}/repos/{owner}/{repo}/commits"
        params: Dict[str, Any] = {
            "per_page": min(max(per_page, 1), 100),
        }
        # GitHub's author filter accepts a username or author email only on
        # some API versions; email matching is handled locally by the caller.
        if author and "@" not in author:
            params["author"] = author
        if since:
            params["since"] = since
        if until:
            params["until"] = until
        response = await self._make_request("GET", url, params=params)
        return response.json()
    
    async def get_commit_check_runs(self, owner: str, repo: str, sha: str) -> Dict[str, Any]:
        """
        Fetch check runs for a specific commit (CI/CD status).
        
        Args:
            owner: Repository owner
            repo: Repository name
            sha: Commit SHA
            
        Returns:
            Check runs data
        """
        url = f"{self.base_url}/repos/{owner}/{repo}/commits/{sha}/check-runs"
        response = await self._make_request("GET", url)
        return response.json()

    async def list_workflow_runs(self, owner: str, repo: str, sha: str, *, page: int = 1) -> Dict[str, Any]:
        """Read Actions runs filtered to an exact commit; never a branch fallback."""
        response = await self._make_request("GET", f"{self.base_url}/repos/{owner}/{repo}/actions/runs",
            params={"head_sha": sha, "per_page": 100, "page": page})
        return response.json()

    async def list_workflow_jobs(self, owner: str, repo: str, run_id: int, attempt: int, *, page: int = 1) -> Dict[str, Any]:
        """Pin jobs to a run attempt so reruns cannot silently replace evidence."""
        response = await self._make_request("GET",
            f"{self.base_url}/repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs",
            params={"per_page": 100, "page": page})
        return response.json()
    
    async def list_pull_requests(
        self, 
        owner: str, 
        repo: str, 
        state: str = "open",
        per_page: int = 30
    ) -> List[Dict[str, Any]]:
        """
        List pull requests for a repository.
        
        Args:
            owner: Repository owner
            repo: Repository name
            state: PR state (open, closed, all)
            per_page: Results per page
            
        Returns:
            List of PRs
        """
        url = f"{self.base_url}/repos/{owner}/{repo}/pulls"
        params = {
            "state": state,
            "per_page": per_page,
            "sort": "updated",
            "direction": "desc"
        }
        response = await self._make_request("GET", url, params=params)
        return response.json()
    
    async def get_repository(self, owner: str, repo: str) -> Dict[str, Any]:
        """
        Fetch repository details.
        
        Args:
            owner: Repository owner
            repo: Repository name
            
        Returns:
            Repository data
        """
        url = f"{self.base_url}/repos/{owner}/{repo}"
        response = await self._make_request("GET", url)
        return response.json()

    async def get_actions_public_key(self, owner: str, repo: str) -> Dict[str, Any]:
        """Fetch the public key GitHub requires for Actions secret encryption."""
        url = f"{self.base_url}/repos/{owner}/{repo}/actions/secrets/public-key"
        response = await self._make_request("GET", url)
        return response.json()

    async def set_actions_secret(
        self, owner: str, repo: str, name: str, value: str, public_key: Dict[str, Any]
    ) -> None:
        """Create or update an encrypted repository Actions secret."""
        sealed_box = SealedBox(PublicKey(base64.b64decode(public_key["key"])))
        encrypted_value = base64.b64encode(
            sealed_box.encrypt(value.encode("utf-8"))
        ).decode("ascii")
        url = f"{self.base_url}/repos/{owner}/{repo}/actions/secrets/{name}"
        response = await self._make_request(
            "PUT",
            url,
            json={"encrypted_value": encrypted_value, "key_id": public_key["key_id"]},
        )
        if response.status_code not in (201, 204):
            response.raise_for_status()

    async def get_file(
        self, owner: str, repo: str, path: str, ref: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """Return a repository file, or None when it does not exist."""
        url = f"{self.base_url}/repos/{owner}/{repo}/contents/{path}"
        try:
            params = {"ref": ref} if ref else None
            response = await self._make_request("GET", url, params=params)
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                return None
            raise
        return response.json()

    async def get_workflow_run(self, owner: str, repo: str, run_id: int) -> dict:
        response = await self._make_request('GET', f'{self.base_url}/repos/{owner}/{repo}/actions/runs/{run_id}')
        return response.json()

    async def recent_completed_workflows(self, owner: str, repo: str) -> list[dict]:
        response = await self._make_request(
            'GET', f'{self.base_url}/repos/{owner}/{repo}/actions/runs',
            params={'status': 'completed', 'per_page': 20},
        )
        return response.json()['workflow_runs']

    async def compare_revision_page(self, owner, repo, base, target, page, per_page):
        response = await self._make_request(
            "GET", f"{self.base_url}/repos/{owner}/{repo}/compare/{base}...{target}",
            params={"page": page, "per_page": per_page},
        )
        return response.json(), "next" in response.links

    async def commit_pull_request_page(self, owner, repo, sha, page, per_page):
        response = await self._make_request(
            "GET", f"{self.base_url}/repos/{owner}/{repo}/commits/{sha}/pulls",
            params={"page": page, "per_page": per_page},
        )
        return response.json(), "next" in response.links

    async def pull_request_commit_page(self, owner, repo, number, page, per_page):
        response = await self._make_request(
            "GET", f"{self.base_url}/repos/{owner}/{repo}/pulls/{number}/commits",
            params={"page": page, "per_page": per_page},
        )
        return response.json(), "next" in response.links

    async def get_workflow_artifacts(self, owner: str, repo: str, run_id: int, *, page=None) -> dict:
        response = await self._make_request('GET', f'{self.base_url}/repos/{owner}/{repo}/actions/runs/{run_id}/artifacts',
                                            params={'per_page': 20} if page is None else {'per_page': 100, 'page': page})
        return response.json()

    async def dependency_blob(self, owner, repo, sha):
        response = await self._make_request("GET", f"{self.base_url}/repos/{owner}/{repo}/git/blobs/{sha}")
        return response.json()

    async def dependency_actions(self, owner, repo, route, *, params=None):
        response = await self._make_request("GET", f"{self.base_url}/repos/{owner}/{repo}/actions/{route}", params=params)
        return response.json(), "next" in response.links

    async def dependency_branch(self, owner, repo, branch):
        from urllib.parse import quote

        response = await self._make_request("GET", f"{self.base_url}/repos/{owner}/{repo}/branches/{quote(branch, safe='')}")
        return response.json()

    async def create_dependency_setup_pr(self, owner, repo, default, base, branch, path, encoded):
        from urllib.parse import quote

        root = f"{self.base_url}/repos/{owner}/{repo}"
        params = {"head": f"{owner}:{branch}", "base": default, "state": "open", "per_page": 2}
        opened = (await self._make_request("GET", f"{root}/pulls", params=params)).json()
        if len(opened) > 1:
            raise ValueError("Ambiguous setup pull request")
        try:
            existing = await self.dependency_branch(owner, repo, branch)
        except httpx.HTTPStatusError as error:
            if error.response.status_code != 404 or opened:
                raise
            await self._make_request("POST", f"{root}/git/refs", json={"ref": f"refs/heads/{branch}", "sha": base})
            existing = {"commit": {"sha": base}}
        head = existing["commit"]["sha"]
        if head == base and not opened:
            await self._make_request("PUT", f"{root}/contents/{quote(path, safe='/')}", json={
                "message": "Add Samanvaya dependency evidence workflow", "content": encoded, "branch": branch,
            })
            head = (await self.dependency_branch(owner, repo, branch))["commit"]["sha"]
        commit = await self.get_commit(owner, repo, head)
        files = commit.get("files", [])
        file = await self.get_file(owner, repo, path, ref=head)
        if ([parent.get("sha") for parent in commit.get("parents", [])] != [base]
                or len(files) != 1 or files[0].get("filename") != path or files[0].get("status") != "added"
                or not file or file.get("type") != "file" or file.get("encoding") != "base64"
                or "".join(file.get("content", "").split()) != encoded):
            raise ValueError("Existing setup branch contains unexpected changes")
        if opened:
            if opened[0].get("head", {}).get("sha") != head:
                raise ValueError("Setup pull request head changed")
            return opened[0]
        result = await self._make_request("POST", f"{root}/pulls", json={
            "title": "Set up Samanvaya dependency evidence", "head": branch, "base": default,
            "body": "Review the dependency audit workflow and its read-only permissions before merging.",
        })
        return result.json()

    async def dependency_pr_files(self, owner, repo, number):
        response = await self._make_request("GET", f"{self.base_url}/repos/{owner}/{repo}/pulls/{number}/files",
                                            params={"per_page": 2})
        if "next" in response.links:
            raise ValueError("Setup pull request includes additional files")
        return response.json()

    async def dependency_repository_admin(self, owner, repo, login):
        response = await self._make_request(
            "GET", f"{self.base_url}/repos/{owner}/{repo}/collaborators/{login}/permission",
        )
        return response.json().get("permission") == "admin"

    async def download_workflow_artifact(self, owner: str, repo: str, artifact_id: int) -> bytes:
        """Bounded download; never forward the GitHub token to artifact storage."""
        from integrations.github.test_artifacts import MAX_ARCHIVE_BYTES
        url = f'{self.base_url}/repos/{owner}/{repo}/actions/artifacts/{artifact_id}/zip'
        return await self._download_actions_file(url, MAX_ARCHIVE_BYTES, 'artifact')

    async def download_workflow_job_log(self, owner: str, repo: str, job_id: int) -> str:
        url = f'{self.base_url}/repos/{owner}/{repo}/actions/jobs/{job_id}/logs'
        return (await self._download_actions_file(url, 512 * 1024, 'job log')).decode('utf-8', errors='replace')

    async def _download_actions_file(self, url: str, max_bytes: int, kind: str) -> bytes:
        from urllib.parse import urlparse

        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
            async with client.stream('GET', url, headers=self.headers) as response:
                if response.status_code not in (301, 302, 303, 307, 308):
                    response.raise_for_status()
                    raise ValueError(f'Expected GitHub {kind} storage redirect')
                destination = response.headers.get('location', '')
            parsed = urlparse(destination)
            if (parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port not in (None, 443)
                    or not parsed.hostname or not any(parsed.hostname.endswith(suffix) for suffix in
                        ('.blob.core.windows.net', '.githubusercontent.com', '.actions.githubusercontent.com'))):
                raise ValueError(f'Unsupported {kind} storage host')
            body = bytearray()
            async with client.stream('GET', destination) as download:
                download.raise_for_status()
                async for chunk in download.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise ValueError(f'{kind.capitalize()} download exceeds bounds')
            return bytes(body)

    async def get_source_tree(self, owner: str, repo: str, revision: str) -> Dict[str, Any]:
        """List source paths at a specific revision; discovery applies its own bounds."""
        response = await self._make_request(
            "GET", f"{self.base_url}/repos/{owner}/{repo}/git/trees/{revision}", params={"recursive": "1"},
        )
        return response.json()

    async def upsert_file(
        self,
        owner: str,
        repo: str,
        path: str,
        content: str,
        message: str,
        branch: Optional[str] = None,
        sha: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create or update a repository file through the Contents API."""
        url = f"{self.base_url}/repos/{owner}/{repo}/contents/{path}"
        payload: Dict[str, Any] = {
            "message": message,
            "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        }
        if branch:
            payload["branch"] = branch
        if sha:
            payload["sha"] = sha
        response = await self._make_request("PUT", url, json=payload)
        return response.json()
    
    async def list_repositories(self, org: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        List repositories for authenticated user or organization.
        
        Args:
            org: Organization name (optional)
            
        Returns:
            List of repositories
        """
        if org:
            url = f"{self.base_url}/orgs/{org}/repos"
        else:
            url = f"{self.base_url}/user/repos"
        
        params = {
            "per_page": 100,
            "sort": "updated",
            "direction": "desc"
        }
        response = await self._make_request("GET", url, params=params)
        return response.json()

    async def list_branches(
        self, owner: str, repo: str, per_page: int = 100
    ) -> List[Dict[str, Any]]:
        """List branches for a repository using read-only GitHub API access."""
        url = f"{self.base_url}/repos/{owner}/{repo}/branches"
        params = {"per_page": min(max(per_page, 1), 100)}
        response = await self._make_request("GET", url, params=params)
        return response.json()
    
    async def get_authenticated_user(self) -> Dict[str, Any]:
        """
        Get authenticated user information.
        
        Returns:
            User data and rate limit info
        """
        url = f"{self.base_url}/user"
        response = await self._make_request("GET", url)
        user_data = response.json()
        
        # Add rate limit info from headers
        user_data["rate_limit"] = {
            "limit": int(response.headers.get("X-RateLimit-Limit", "0")),
            "remaining": int(response.headers.get("X-RateLimit-Remaining", "0")),
            "reset": int(response.headers.get("X-RateLimit-Reset", "0"))
        }
        
        return user_data
    
    async def check_token_validity(self) -> bool:
        """
        Check if the configured GitHub token is valid.
        
        Returns:
            True if token is valid, False otherwise
        """
        try:
            await self.get_authenticated_user()
            return True
        except Exception:
            return False
