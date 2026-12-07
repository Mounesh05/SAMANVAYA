"""Collects the evidence behind a person's contribution credit. No scoring here.

Every area answers two questions: what did this person do, and how much of that work was there?
The same item never counts twice, and nobody earns credit for handling their own work.
"""

import logging
from datetime import datetime, timedelta, timezone
from math import ceil
from typing import Any, Dict, Optional

from core import database
from integrations.github.client import GitHubClient
from repositories.pr_repository import PRRepository
from repositories.task_repository import TaskRepository

logger = logging.getLogger(__name__)

WAITING_GRACE = timedelta(days=2)  # work that only just arrived is not yet anyone's backlog
SIGN_OFF_RESULTS = {"done", "in_progress", "changes_requested"}
REVIEWER_ROLES = {"DEVELOPER", "LEAD"}
MAX_GITHUB_PRS = 100


def _login(value) -> str:
    return str(value or "").strip().lower()


def fair_share(by_person: Dict[str, set], waiting: set, me: str, peers: set) -> Dict[str, int]:
    """My items, against an equal split of everything people in my role handled or left waiting."""
    handled = set().union(*(by_person.get(peer, set()) for peer in peers))
    mine = by_person.get(me, set())
    return {"done": len(mine), "available": ceil(len(handled | waiting) / max(len(peers), 1))}


class DeveloperDataAggregator:
    def __init__(self, github_token: Optional[str] = None):
        self.github_client = GitHubClient(token=github_token)
        self.pr_repo = PRRepository()
        self.task_repo = TaskRepository()

    async def collect_scoring_evidence(self, scope, subject):
        """Additive canonical collection; never invokes the contribution-credit pipeline."""
        from intelligence.performance_evidence_collection import collect_local_evidence
        return await collect_local_evidence(scope, subject)

    async def collect_role_evidence(self, employee_id: str, role: str, period_start: datetime,
                                    period_end: datetime) -> Dict[str, Optional[Dict[str, Any]]]:
        """{area: measure} for contribution_credit.ROLE_AREAS[role]; None where GitHub could not answer.

        Database errors are raised: an unreadable record must never become a low score.
        """
        me = await database.col("users").find_one({"employee_id": employee_id}, {"_id": 0}) or {}
        work = await _Workplace(self, me, role, period_start, period_end).load()
        if role == "QA":
            return {"sign_offs": work.sign_offs(), "testing": await work.testing(), "delivery": await work.delivery()}
        if role == "DEVOPS":
            return {"delivery": await work.delivery(), "incidents": await work.incidents(),
                    "release_decisions": await work.release_decisions()}
        if role == "LEAD":
            return {"team_delivery": await work.team_delivery(), "reviews": await work.lead_reviews(),
                    "unblocking": work.unblocking()}
        return {"delivery": await work.delivery(), "reviewed_code": await work.reviewed_code(),
                "code_reviews": await work.code_reviews()}

    @staticmethod
    def _in_period(pr: dict, start: str, end: str) -> bool:
        """Merged PRs count when merged; others when opened. Half-open [start, end)."""
        when = pr.get("merged_at") or pr.get("created_at") or ""
        return isinstance(when, str) and start <= when < end

    async def _collect_pull_requests(self, developer_id: str, start_date: datetime, end_date: datetime) -> list:
        """PRs this person authored in the period, across their projects and organisation."""
        start, end = start_date.isoformat(), end_date.isoformat()
        return [pr for pr in await self.pr_repo.find_by_employee(developer_id) if self._in_period(pr, start, end)]

    async def _collect_code_reviews(self, developer_id: str, start_date: datetime,
                                    end_date: datetime) -> Optional[Dict[str, set]]:
        """Teammates' PRs this person reviewed in the period, and those that were open to review.

        Matched by the person's GitHub login only: an empty or partial identity never matches anyone.
        None when there is no login or GitHub could not answer.
        """
        person = await database.col("users").find_one({"employee_id": developer_id}, {"_id": 0}) or {}
        login = _login(person.get("github_username"))
        if not login:
            return None
        start, end = start_date.isoformat(), end_date.isoformat()
        # Only PRs open at some point in the period can carry a review submitted in it.
        candidates = [pr for pr in await self.pr_repo.find_for_member(person)
                      if "/" in str(pr.get("repo_id") or "") and pr.get("pr_number")
                      and _login(pr.get("author_login")) != login
                      and str(pr.get("created_at") or "") < end
                      and (pr.get("status") == "open" or str(pr.get("merged_at") or pr.get("closed_at") or end) >= start)]
        # shortcut: GitHub is asked about the newest MAX_GITHUB_PRS PRs per evaluation; store reviews at sync time if teams outgrow it.
        candidates = sorted(candidates, key=lambda pr: str(pr.get("created_at") or ""), reverse=True)[:MAX_GITHUB_PRS]
        reviewed = set()
        for pr in candidates:
            reviews = await self._github_reviews(pr)
            if reviews is None:
                return None
            if any(_login((r.get("user") or {}).get("login")) == login
                   and start <= str(r.get("submitted_at") or "") < end for r in reviews):
                reviewed.add((pr["repo_id"], pr["pr_number"]))
        return {"reviewed": reviewed, "available": {(pr["repo_id"], pr["pr_number"]) for pr in candidates}}

    async def _github_reviews(self, pr: dict) -> Optional[list]:
        owner, repo = pr["repo_id"].split("/", 1)
        try:
            return await self.github_client.get_pr_reviews(owner, repo, pr["pr_number"])
        except Exception as exc:
            logger.warning("Reviews of %s#%s are unavailable: %s", pr["repo_id"], pr["pr_number"], exc)
            return None


class _Workplace:
    """One person's projects, colleagues and workflow history for the period."""

    def __init__(self, source: DeveloperDataAggregator, me: dict, role: str, start: datetime, end: datetime):
        self.source, self.me, self.role, self.start, self.end = source, me, role, start, end
        self.id = me.get("employee_id")
        self.window = {"$gte": start.isoformat(), "$lt": end.isoformat()}
        now = datetime.now(timezone.utc)
        # What is waiting today says nothing about a quarter that is over.
        self.is_current = start <= now.replace(tzinfo=None) < end
        self.grace = (now - WAITING_GRACE).isoformat()

    async def _find(self, name: str, query: dict) -> list:
        return await database.col(name).find(query, {"_id": 0}).to_list(None)

    async def load(self):
        self.projects = await self.source.pr_repo._member_project_ids(self.me)
        in_projects = {"project_id": {"$in": self.projects}}
        teams = {p["team_id"] for p in await self._find("projects", {"id": {"$in": self.projects}}) if p.get("team_id")}
        org = await self._find("users", {"org_id": self.me.get("org_id"), "is_active": {"$ne": False}})
        self.colleagues = [u for u in org if set(u.get("project_ids") or []) & set(self.projects) or u.get("team_id") in teams]
        self.peers = {u["employee_id"] for u in self.colleagues if str(u.get("role", "")).upper() == self.role} | {self.id}
        self.tasks = await self._find("tasks", in_projects)
        self.items = {item["id"]: item for item in self.tasks + await self._find("stories", in_projects)}
        # shortcut: the projects' items are matched in memory; add project_id to transitions if projects reach tens of thousands.
        self.moves = [m for m in await self._find("transitions", {"created_at": self.window}) if m["item_id"] in self.items]
        self.moves.sort(key=lambda m: m["created_at"])
        return self

    def _others_item(self, move: dict) -> bool:
        return self.items[move["item_id"]].get("assignee_id") != move["changed_by"]

    def _waiting(self, status: str) -> set:
        """Other people's items sitting in a status for longer than the grace time."""
        if not self.is_current:
            return set()
        entered = {m["item_id"]: m["created_at"] for m in self.moves if m["to_status"] == status}
        return {key for key, item in self.items.items() if item.get("status") == status
                and item.get("assignee_id") != self.id and entered.get(key, "") < self.grace}

    # ── Own work ────────────────────────────────────────────────────────────

    async def delivery(self):
        tasks = await self.source.task_repo.find_by_assignee_and_date(self.id, self.start, self.end)
        done = [t for t in tasks if t.get("status") == "done"]
        # Waiting for a reviewer, or blocked, is not the assignee's shortfall.
        open_work = [t for t in tasks if t.get("status") not in {"done", "review", "blocked"}]
        return {"done": len(done), "available": len(done) + len(open_work)}

    async def reviewed_code(self):
        """Merged work a teammate approved or merged. PRs naming the same task are one piece of work."""
        from domain.services.task_progress_service import task_ids_in
        mine = _login(self.me.get("github_username"))
        if not mine:
            return None
        teammates = {_login(u.get("github_username")) for u in self.colleagues} - {"", mine}
        if not teammates:
            return {"done": 0, "available": 0}  # nobody could have approved it
        prs = [pr for pr in await self.source._collect_pull_requests(self.id, self.start, self.end)
               if pr.get("status") == "merged" and "/" in str(pr.get("repo_id") or "")]
        work: Dict[str, bool] = {}
        for pr in prs:
            named = task_ids_in({"title": pr.get("title"), "body": pr.get("description"), "head": {"ref": pr.get("branch")}})
            key = named[0] if named else f"{pr['repo_id']}#{pr['pr_number']}"
            approved = _login(pr.get("merged_by_login")) in teammates
            if not approved:
                reviews = await self.source._github_reviews(pr)
                if reviews is None:
                    return None
                approved = any(_login((r.get("user") or {}).get("login")) in teammates
                               and str(r.get("state")).upper() == "APPROVED" for r in reviews)
            work[key] = work.get(key, True) and approved
        # A team that works through PRs expects a few from every developer.
        team_uses_prs = any(self.source._in_period(pr, self.window["$gte"], self.window["$lt"])
                            for pr in await self.source.pr_repo.find_for_member(self.me))
        return {"done": sum(work.values()), "available": max(len(work), 3 if team_uses_prs else 0)}

    # ── Work for others ─────────────────────────────────────────────────────

    async def code_reviews(self):
        found = await self.source._collect_code_reviews(self.id, self.start, self.end)
        if found is None:
            return None
        reviewers = [u for u in self.colleagues if str(u.get("role", "")).upper() in REVIEWER_ROLES and u.get("github_username")]
        return {"done": len(found["reviewed"]), "available": ceil(len(found["available"]) / max(len(reviewers), 1))}

    def _signed_off(self) -> Dict[str, set]:
        result: Dict[str, set] = {}
        for move in self.moves:
            # Passing and failing count the same, so there is no reward for waving work through.
            if move["from_status"] == "review" and move["to_status"] in SIGN_OFF_RESULTS and self._others_item(move):
                result.setdefault(move["changed_by"], set()).add(move["item_id"])
        return result

    def sign_offs(self):
        return fair_share(self._signed_off(), self._waiting("review"), self.id, self.peers)

    async def lead_reviews(self):
        """Sign-offs on the board plus teammates' PRs reviewed or merged on GitHub."""
        on_github = bool(_login(self.me.get("github_username")))  # without it, board sign-offs alone are measured
        found = await self.source._collect_code_reviews(self.id, self.start, self.end) if on_github else {"reviewed": set()}
        if found is None:
            return None
        handled, waiting = self._signed_off(), self._waiting("review")
        logins = {_login(u.get("github_username")): u["employee_id"] for u in self.colleagues if u.get("github_username")}
        handled.setdefault(self.id, set()).update(found["reviewed"])
        for pr in await self.source.pr_repo.find_for_member(self.me):
            key, author = (pr.get("repo_id"), pr.get("pr_number")), logins.get(_login(pr.get("author_login")))
            merger = logins.get(_login(pr.get("merged_by_login")))
            if merger and merger != author and self.source._in_period(pr, self.window["$gte"], self.window["$lt"]):
                handled.setdefault(merger, set()).add(key)
            elif (on_github and self.is_current and pr.get("status") == "open" and author != self.id
                  and str(pr.get("created_at") or "") < self.grace):
                waiting.add(key)
        return fair_share(handled, waiting, self.id, self.peers)

    def unblocking(self):
        handled: Dict[str, set] = {}
        blocked_by: Dict[str, str] = {}
        for move in self.moves:
            if move["to_status"] == "blocked":
                blocked_by[move["item_id"]] = move["changed_by"]
            # Clearing a block you set yourself is not unblocking.
            elif (move["from_status"] == "blocked" and self._others_item(move)
                  and blocked_by.get(move["item_id"]) != move["changed_by"]):
                handled.setdefault(move["changed_by"], set()).add(move["item_id"])
        return fair_share(handled, self._waiting("blocked"), self.id, self.peers)

    async def team_delivery(self):
        """Per person, so a big team is no advantage."""
        done = [t for t in self.tasks if t.get("status") == "done"
                and self.window["$gte"] <= str(t.get("completed_at") or "") < self.window["$lt"]]
        open_work = [t for t in self.tasks if t.get("status") != "done"
                     and str(t.get("created_at") or "") < self.window["$lt"]]
        people = max(len({t.get("assignee_id") for t in done + open_work} - {None, ""}), 1)
        return {"done": len(done) / people, "available": (len(done) + len(open_work)) / people, "count": len(done)}

    async def testing(self):
        """Distinct test cases run, plus two for each defect someone else confirmed by fixing it."""
        in_projects = {"project_id": {"$in": self.projects}}
        cases = {e["test_case_id"] for e in await self._find("qa_test_executions",
                 {**in_projects, "executed_by": self.id, "executed_at": self.window})}
        confirmed = 0
        for defect in await self._find("qa_defects", {**in_projects, "reporter_id": self.id}):
            fixed = next((h["at"] for h in defect.get("history") or []
                          if h.get("status") == "FIXED" and h.get("actor_id") != self.id), "")
            confirmed += self.window["$gte"] <= fixed < self.window["$lt"]
        active = await database.col("qa_test_cases").count_documents({**in_projects, "is_archived": {"$ne": True}})
        return {"done": len(cases) + 2 * confirmed, "available": ceil(active / len(self.peers)), "count": len(cases) + confirmed}

    async def incidents(self):
        handled: Dict[str, set] = {}
        waiting = set()
        for incident in await self._find("incidents", {"project_id": {"$in": self.projects}}):
            timeline = incident.get("timeline") or []
            owner = incident.get("assignee_id")
            if incident.get("status") in {"resolved", "closed"}:
                owner = owner or next((e.get("by") for e in reversed(timeline) if e.get("action") == "resolved"), None)
                # An incident nobody else ever touched proves nothing.
                if (self.window["$gte"] <= str(incident.get("resolved_at") or "") < self.window["$lt"]
                        and {incident.get("reporter_id"), *(e.get("by") for e in timeline)} - {owner}):
                    handled.setdefault(owner, set()).add(incident["id"])
            elif self.is_current and (not owner or owner in self.peers) and str(incident.get("created_at") or "") < self.grace:
                waiting.add(incident["id"])
        return fair_share(handled, waiting, self.id, self.peers)

    async def release_decisions(self):
        """Approvals and holds, per task or release candidate. Both count the same."""
        releases = [r["_id"] for r in await database.col("release_candidates").find(
            {"project_id": {"$in": self.projects}}, {"_id": 1}).to_list(None)]
        rows = (await self._find("release_decisions", {"project_id": {"$in": self.projects}, "record.recorded_at": self.window})
                + await self._find("release_revisions", {"release_id": {"$in": releases}, "record.recorded_at": self.window}))
        handled: Dict[str, set] = {}
        verified = set()
        for row in rows:
            record, key = row["record"], row.get("task_id") or row.get("release_id")
            action = record.get("decision") or record.get("action")
            if action in {"approve", "hold"}:
                handled.setdefault(record["actor_id"], set()).add(key)
            elif action == "verify_qa" and record["recorded_at"] < self.grace:
                verified.add(key)
        return fair_share(handled, verified, self.id, self.peers)
