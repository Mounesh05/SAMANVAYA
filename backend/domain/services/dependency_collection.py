"""Project-approved, outbound reconciliation of dependency audit evidence."""

import asyncio
import base64
import hashlib
import hmac
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
from bson import BSON
from fastapi import HTTPException
from packaging.version import Version
from pymongo.errors import DuplicateKeyError

from core.config import settings
from core.database import col
from domain.services.ai_evidence_service import _file, _repository
from domain.services.release_discovery import _time, artifact_inventory, verify_trusted_run
from integrations.github.ci_evidence import failure_details
from integrations.github.client import GitHubClient
from integrations.github.dependency_audit_runner import NPM_VERSION, PIP_AUDIT_VERSION, python_pins
from integrations.github.dependency_inventory import SHA, WORKFLOW, WORKFLOW_PATH, inventory, read_blob
from integrations.github.dependency_manifest import locked_python_pins
from integrations.github.dependency_workflow import MAX_WORKFLOW_BYTES, SCHEMA, generate_workflow, workflow_settings
from integrations.github.test_artifacts import parse_archive
from repositories.project_repository import ProjectRepository

logger = logging.getLogger(__name__)
CONFIGS = "dependency_collection_configs"
RECEIPTS = "dependency_collection_receipts"
TRUSTED_EVENTS = ("push", "schedule", "workflow_dispatch")
LEASE_SECONDS = 300
SCAN_PREVIEW_LIMIT = 3


class AttemptChanged(ValueError):
    """The latest run or artifact inventory must be observed again."""


def utcnow():
    return datetime.now(timezone.utc)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def positive(value):
    return type(value) is int and 0 < value < 2**63


async def read(operation):
    for delay in (0.2, 0.4, None):
        try:
            return await operation()
        except httpx.HTTPError as error:
            if delay is None or failure_details(error)["kind"] != "transient_error":
                raise
            await asyncio.sleep(delay)


async def pages(operation, key, limit=4):
    rows, total = [], None
    for page in range(1, limit + 1):
        data, more = await read(lambda: operation(page))
        batch, count = data.get(key), data.get("total_count")
        if (not isinstance(batch, list) or type(count) is not int or count < 0
                or any(not isinstance(row, dict) for row in batch) or total not in (None, count)):
            raise ValueError("GitHub inventory changed or is incomplete")
        total = count
        rows.extend(batch)
        if not more and len(rows) == count and len({row.get("id") for row in rows}) == count:
            return rows
        if not more or not batch or len(rows) >= count:
            break
    raise ValueError("GitHub inventory exceeds reconciliation bounds or is incomplete")


def validate_metadata(meta, reports, item, run, scope, component, workflow):
    owner_repo = scope["repository"]
    expected = {
        "schema": SCHEMA, "repository_id": scope["repository_id"], "revision": run["head_sha"],
        "event": run["event"], "run_id": run["id"], "attempt": run["run_attempt"],
        "artifact_name": item["name"], "component": component["id"],
    }
    workflow_repository, separator, workflow_ref = str(meta.get("workflow_ref", "")).partition(f"/{workflow}@")
    if (any(type(meta.get(key)) is not type(value) or meta[key] != value for key, value in expected.items())
            or str(meta.get("repository", "")).casefold() != owner_repo.casefold()
            or not separator or workflow_repository.casefold() != owner_repo.casefold()
            or workflow_ref != f"refs/heads/{run['head_branch']}"
            or not _time(run["run_started_at"]) <= _time(meta["timestamp"]) <= _time(item["created_at"])):
        raise ValueError("Dependency artifact metadata does not match the GitHub attempt")
    audit = meta.get("audit")
    tool = component["tool"]
    if (not isinstance(audit, dict) or audit.get("tool") != tool or audit.get("scope") != component["scope"]
            or audit.get("version") != (PIP_AUDIT_VERSION if tool == "pip-audit" else NPM_VERSION)
            or audit.get("status") not in {"partial", "complete", "unavailable", "failed", "skipped"}
            or audit.get("inputs") != component["inputs"]):
        raise ValueError("Dependency audit inputs or auditor do not match the approved contract")
    status = audit["status"]
    if ((len(reports) != int(status in {"partial", "complete"}))
            or (status == "complete" and component["scope"] == "exact_python_pins")
            or (status == "partial" and component["scope"] != "exact_python_pins")):
        raise ValueError("Dependency audit result conflicts with its claimed completeness")
    return status


class DependencyCollection:
    def __init__(self, client=None, writer=None):
        self.client = client or GitHubClient()
        # A dedicated setup token is optional; one-token installs open the setup PR with GITHUB_TOKEN.
        token = settings.GITHUB_EVIDENCE_SETUP_TOKEN or settings.GITHUB_TOKEN
        self.writer = writer or (GitHubClient(token) if token else None)

    async def scope(self, project, org):
        linked = await ProjectRepository().find_by_id(project)
        if (not isinstance(org, str) or not org or not linked or linked.get("org_id") != org
                or linked.get("organization_id", org) != org):
            raise HTTPException(403, "Authorized project organization required")
        owner, repo = await _repository(project, org)
        info = await read(lambda: self.client.get_repository(owner, repo))
        identity, canonical = info.get("id"), info.get("full_name")
        if not positive(identity) or not isinstance(canonical, str) or canonical.casefold() != f"{owner}/{repo}".casefold():
            raise ValueError("GitHub repository identity changed")
        owner, repo = canonical.split("/")
        return {"project_id": project, "organization_id": org, "repository": f"{owner}/{repo}",
                "repository_id": identity}, owner, repo, info["default_branch"]

    async def preview(self, project, org, branches=None, schedule="", retention=30, existing=None):
        scope, owner, repo, default = await self.scope(project, org)
        requested = workflow_settings(branches if branches is not None else [default], schedule, retention)
        if requested["schedule"] and default not in requested["branches"]:
            raise ValueError("Scheduled audits run on the default branch. Include that branch or remove the schedule.")
        for branch in requested["branches"]:
            if branch != default and (await read(lambda: self.client.dependency_branch(owner, repo, branch))).get("name") != branch:
                raise ValueError("The selected GitHub branch could not be verified")
        entries = {}
        found = await read(lambda: inventory(self.client, owner, repo, default, workflow_entries=entries))
        actions = await pages(lambda page: self.client.dependency_actions(
            owner, repo, "workflows", params={"page": page, "per_page": 100},
        ), "workflows", 2)
        listed = {item.get("path"): item for item in actions if WORKFLOW_PATH.fullmatch(str(item.get("path", "")))}
        producers, compatible_sources = [], {}
        yaml_text = ""
        path = existing or WORKFLOW
        if existing and (not WORKFLOW_PATH.fullmatch(existing) or existing not in found["workflows"]):
            raise ValueError("The selected workflow does not exist at the default revision")
        for workflow in found["workflows"]:
            if workflow not in listed and workflow != WORKFLOW:
                continue
            entry = entries[workflow]
            if entry["size"] > MAX_WORKFLOW_BYTES and workflow != path:
                producers.append({"path": workflow, "id": listed.get(workflow, {}).get("id"),
                                  "active": listed.get(workflow, {}).get("state") == "active", "compatible": False})
                continue
            source = (await read(lambda: read_blob(self.client, owner, repo, entry, MAX_WORKFLOW_BYTES))).decode("utf-8")
            compatible = SCHEMA in source and "quality-evidence.json" in source and "dependency-advisories-" in source
            producers.append({"path": workflow, "id": listed.get(workflow, {}).get("id"),
                              "active": listed.get(workflow, {}).get("state") == "active", "compatible": compatible,
                              "sha256": digest(source.encode())})
            if compatible and listed.get(workflow, {}).get("state") == "active":
                compatible_sources[workflow] = source
            if path == workflow:
                if compatible:
                    yaml_text = source
                elif existing or workflow == WORKFLOW:
                    raise ValueError("The workflow path is already occupied by an incompatible file")
        if existing and not yaml_text:
            raise ValueError("The selected workflow does not advertise the compatible artifact contract")
        if not existing and not yaml_text and len(compatible_sources) == 1:
            path, yaml_text = next(iter(compatible_sources.items()))
        if not yaml_text and found["components"]:
            yaml_text = generate_workflow(found["components"], requested)
        return {**scope, **found, "owner": owner, "repo": repo, "default_branch": default,
                "settings": requested, "producers": producers, "path": path, "yaml": yaml_text,
                "workflow_sha256": digest(yaml_text.encode()) if yaml_text else None,
                "already_present": path in found["workflows"], "setup_pr_available": self.writer is not None,
                "permissions": {"contents": "read"}, "trusted_events": list(TRUSTED_EVENTS)}

    async def workflow_file(self, owner, repo, revision, path):
        reference = SimpleNamespace(source_revision=revision, path=path)
        file = await read(lambda: _file(self.client, owner, repo, reference, allow_unpinned=True,
                                       max_source_bytes=MAX_WORKFLOW_BYTES))
        return file["content"]

    async def auto_setup(self, project, org, actor):
        """First-time setup on repository linking: approve the default workflow and open its setup PR.

        Never replaces an existing policy; the repository owner still merges the PR on GitHub.
        """
        state = await col(CONFIGS).find_one({"_id": self.key(project, org)}, {"policy": 1})
        if state and state.get("policy"):
            return None
        preview = await self.preview(project, org)
        if not preview["workflow_sha256"]:
            return None  # no supported dependency manifests to audit
        return await self.approve(project, org, actor, SimpleNamespace(
            branches=None, schedule="", retention=30, existing=None, create_pr=True, manual_pr=None,
            workflow_sha256=preview["workflow_sha256"], revision=preview["revision"]))

    async def approve(self, project, org, actor, request):
        preview = await self.preview(project, org, request.branches, request.schedule, request.retention, request.existing)
        if not preview["workflow_sha256"] or not hmac.compare_digest(preview["workflow_sha256"], request.workflow_sha256):
            raise HTTPException(409, "The workflow preview changed. Review it again before approval.")
        if preview["revision"] != request.revision:
            raise HTTPException(409, "The repository revision changed. Review the current workflow preview.")
        scope = {key: preview[key] for key in ("project_id", "organization_id", "repository", "repository_id")}
        branch = f"samanvaya/dependency-evidence-{preview['workflow_sha256'][:12]}-{preview['revision'][:12]}"
        policy = {"path": preview["path"], "digest": preview["workflow_sha256"], **preview["settings"],
                  "default_branch": preview["default_branch"], "base": preview["revision"], "setup_branch": branch,
                  "adopted": preview["already_present"], "actor": actor}
        policy["identity"] = digest(repr((scope["repository_id"], policy["path"], policy["digest"],
                                          policy["branches"], policy["schedule"], policy["retention"])).encode())
        config = col(CONFIGS)
        key = {"_id": self.key(project, org)}
        if not await config.find_one(key, {"_id": 1}):
            try:
                await config.update_one(key, {"$setOnInsert": {**scope, "status": "setup_required"}}, upsert=True)
            except DuplicateKeyError:
                pass
        lease = await self.acquire(key)
        try:
            state = await config.find_one(key)
            current = state.get("policy") or {}
            same = current.get("identity") == policy["identity"] and state.get("repository_id") == scope["repository_id"]
            pr = request.manual_pr or (current.get("pr") if same else None)
            if same and current.get("setup_head"):
                policy["setup_head"] = current["setup_head"]
            if not preview["already_present"] and same and current.get("base") != policy["base"] and current.get("pr"):
                # A known, open setup request continues to target its original base.
                policy["base"], policy["setup_branch"] = current["base"], current["setup_branch"]
            status = "installation_pr_created" if pr else "awaiting_owner_approval"
            if request.manual_pr or same and current.get("adopted") is False:
                policy["adopted"] = False
            await config.update_one({**key, "lease": lease}, {"$set": {
                **scope, "policy": {**policy, "pr": pr}, "status": status, "approved_at": utcnow(),
                "installation_status": "installation_pending",
            }, "$unset": {"retry_at": "", "failures": "", "error": ""}})
            if request.create_pr and not preview["already_present"] and not pr and self.writer:
                checked, *_ = await self.scope(project, org)
                if checked != scope:
                    raise HTTPException(409, "The connected repository changed during approval")
                await self.check_default(preview["owner"], preview["repo"], preview["default_branch"], preview["revision"])
                writer_repo = await self.writer.get_repository(preview["owner"], preview["repo"])
                if writer_repo.get("id") != scope["repository_id"] or writer_repo.get("default_branch") != policy["default_branch"]:
                    raise ValueError("Setup credential does not match the approved repository")
                try:
                    result = await self.writer.create_dependency_setup_pr(
                        preview["owner"], preview["repo"], policy["default_branch"], policy["base"], policy["setup_branch"],
                        policy["path"], base64.b64encode(preview["yaml"].encode()).decode("ascii"),
                    )
                    if not positive(result.get("number")) or not SHA.fullmatch(result["head"]["sha"]):
                        raise ValueError("GitHub returned an invalid setup pull request")
                    await config.update_one({**key, "lease": lease}, {"$set": {
                        "policy.pr": result["number"], "policy.setup_head": result["head"]["sha"],
                        "status": "installation_pr_created",
                    }})
                except httpx.HTTPStatusError as error:
                    if error.response.status_code not in {401, 403, 404}:
                        raise
                    await config.update_one({**key, "lease": lease}, {"$set": {"status": "manual_installation_required"}})
            elif not preview["already_present"] and not pr:
                await config.update_one({**key, "lease": lease}, {"$set": {"status": "manual_installation_required"}})
        finally:
            await self.release(key, lease)
        return await self.status(project, org)

    @staticmethod
    def key(project, org):
        return digest(f"{org}\0{project}".encode())

    async def acquire(self, key):
        now = utcnow()
        lease = uuid.uuid4().hex
        updated = await col(CONFIGS).find_one_and_update({
            **key, "$or": [{"lease_until": {"$exists": False}}, {"lease_until": {"$lte": now}}],
        }, {"$set": {"lease": lease, "lease_until": now + timedelta(seconds=LEASE_SECONDS)}})
        if updated is None:
            raise HTTPException(409, "Evidence collection is already running for this project")
        return lease

    async def release(self, key, lease):
        await col(CONFIGS).update_one({**key, "lease": lease}, {"$unset": {"lease": "", "lease_until": ""}})

    async def status(self, project, org):
        key = self.key(project, org)
        state = await col(CONFIGS).find_one({"_id": key}, {"_id": 0, "lease": 0, "lease_until": 0})
        if not state:
            return {"status": "discovery_pending", "recent_scans": []}
        policy = state.get("policy") or {}
        scans = await col(RECEIPTS).find(
            {"config_id": key, "policy_identity": policy.get("identity")},
            {"_id": 0, "revision": 1, "workflow_run_id": 1, "run_attempt": 1,
             "completed_at": 1, "status": 1, "components": 1, "unsupported": 1},
        ).sort("completed_at", -1).limit(SCAN_PREVIEW_LIMIT).to_list(SCAN_PREVIEW_LIMIT)
        latest_success = await col(RECEIPTS).find_one({
            "config_id": key, "policy_identity": policy.get("identity"), "status": {"$in": ["available", "partial"]},
        }, {"_id": 0, "revision": 1, "completed_at": 1, "workflow_run_id": 1, "run_attempt": 1},
            sort=[("completed_at", -1)])
        if not state.get("policy") and state.get("status") == "setup_required" and state.get("unsupported"):
            state["status"] = "unsupported_dependency_format" if not state.get("components") else "setup_required"
        return {**state, "recent_scans": scans, "last_successful_scan": latest_success}

    async def check_default(self, owner, repo, default, expected):
        latest = await read(lambda: self.client.dependency_branch(owner, repo, default))
        if latest.get("commit", {}).get("sha") != expected:
            raise HTTPException(409, "The default branch changed. Review the latest installation preview.")

    async def installed(self, scope, owner, repo, default, policy):
        if default != policy["default_branch"]:
            return "workflow_trust_mismatch", None
        if not policy["adopted"]:
            number = policy.get("pr")
            if not number:
                return "manual_installation_required", None
            pr = await read(lambda: self.client.get_pull_request(owner, repo, number))
            branch = pr.get("base", {})
            head = pr.get("head", {})
            if (pr.get("number") != number or branch.get("ref") != default
                    or branch.get("repo", {}).get("id") != scope["repository_id"]
                    or head.get("repo", {}).get("id") != scope["repository_id"]
                    or policy.get("setup_head") and head.get("sha") != policy["setup_head"]):
                return "workflow_trust_mismatch", None
            if not pr.get("merged"):
                return ("awaiting_owner_approval" if pr.get("state") == "open" else "installation_closed"), None
            merger = (pr.get("merged_by") or {}).get("login")
            if not isinstance(merger, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", merger):
                return "workflow_trust_mismatch", None
            if merger.casefold() != owner.casefold() and not await read(
                lambda: self.client.dependency_repository_admin(owner, repo, merger),
            ):
                return "awaiting_owner_approval", None
            files = await read(lambda: self.client.dependency_pr_files(owner, repo, number))
            if len(files) != 1 or files[0].get("filename") != policy["path"] or files[0].get("status") != "added":
                return "workflow_trust_mismatch", None
            try:
                merged_source = await self.workflow_file(owner, repo, pr["merge_commit_sha"], policy["path"])
            except HTTPException as error:
                if error.status_code != 409:
                    raise
                return "workflow_trust_mismatch", None
            if digest(merged_source.encode()) != policy["digest"]:
                return "workflow_trust_mismatch", None
        commit = await read(lambda: self.client.get_commit(owner, repo, default))
        try:
            text = await self.workflow_file(owner, repo, commit["sha"], policy["path"])
        except HTTPException as error:
            if error.status_code != 409:
                raise
            return "workflow_trust_mismatch", None
        if digest(text.encode()) != policy["digest"]:
            return "workflow_trust_mismatch", None
        workflows = await pages(lambda page: self.client.dependency_actions(
            owner, repo, "workflows", params={"page": page, "per_page": 100},
        ), "workflows", 2)
        candidates = [workflow for workflow in workflows if workflow.get("path") == policy["path"]
                      and workflow.get("state") == "active" and positive(workflow.get("id"))]
        if len(candidates) != 1:
            return "installation_pending", None
        return "installed", candidates[0]["id"]

    async def artifact_listing(self, owner, repo, run):
        async def get(page):
            data = await self.client.get_workflow_artifacts(owner, repo, run, page=page)
            count = data.get("total_count")
            return data, type(count) is int and page * 100 < count

        return await pages(get, "artifacts", 3)

    async def receipt(self, owner, repo, scope, policy, summary, workflow_id):
        run_id, attempt, revision, branch = (
            summary.get(key) for key in ("id", "run_attempt", "head_sha", "head_branch")
        )
        run, workflow_digest = await read(lambda: verify_trusted_run(
            self.client, owner, repo, scope["repository_id"], revision, run_id, required_conclusion=None,
            workflow=(policy["path"], (policy["digest"],), branch), allowed_events=TRUSTED_EVENTS, source_limit=MAX_WORKFLOW_BYTES,
        ))
        exact, _ = await read(lambda: self.client.dependency_actions(owner, repo, f"runs/{run_id}/attempts/{attempt}"))
        fields = ("id", "run_attempt", "head_sha", "head_branch", "workflow_id", "event", "status", "conclusion")
        if run["workflow_id"] != workflow_id:
            raise ValueError("Workflow identity changed")
        if run["run_attempt"] != attempt or any(exact.get(key) != run.get(key) for key in fields):
            raise AttemptChanged("The exact completed workflow attempt changed")
        blobs = {}
        discovered = await read(lambda: inventory(self.client, owner, repo, revision, source_blobs=blobs))
        listing = await self.artifact_listing(owner, repo, run_id)
        names = {f"dependency-advisories-{entry['id']}-{run_id}-{attempt}": entry for entry in discovered["components"]}
        selected = [entry for entry in listing if entry.get("name") in names]
        if len({entry["name"] for entry in selected}) != len(selected):
            raise ValueError("Duplicate dependency component artifacts")
        present = [entry for entry in selected if entry.get("expired") is not True]
        artifacts = await artifact_inventory(
            self.client, owner, repo, scope["repository_id"], revision, run,
            listing={"total_count": len(present), "artifacts": present}, maximum=len(names),
        )
        results = {entry["id"]: {**entry, "status": "missing"} for entry in discovered["components"]}
        for row in selected:
            if row.get("expired") is True:
                results[names[row["name"]]["id"]]["status"] = "expired"
        reports = []
        for item in artifacts:
            entry = names[item["name"]]
            raw = await read(lambda: self.client.download_workflow_artifact(owner, repo, item["id"]))
            if len(raw) != item["size_bytes"] or not hmac.compare_digest(digest(raw), item["digest"]):
                raise ValueError("Dependency artifact integrity verification failed")
            native, meta = [], {}
            parse_archive(raw, dependency_reports=native, dependency_metadata=meta)
            status = validate_metadata(meta, native, item, run, scope, entry, policy["path"])
            results[entry["id"]].update(status=status, artifact_id=item["id"], artifact_sha256=item["digest"],
                                       version=meta["audit"]["version"], timestamp=meta["timestamp"])
            reason = meta["audit"].get("reason")
            if reason in ("no_exact_python_pins", "unsupported_python_options", "unsupported_npm_inputs", "auditor_failed"):
                results[entry["id"]]["reason"] = reason
            if entry["tool"] == "pip-audit" and type(meta["audit"].get("skipped_count")) is int:
                results[entry["id"]]["skipped_count"] = meta["audit"]["skipped_count"]
            if not native:
                continue
            report = native[0]
            provenance = {"repository": scope["repository"], "repository_id": scope["repository_id"],
                          "commit_sha": revision, "workflow_run_id": run_id, "run_attempt": attempt,
                          "workflow_conclusion": run["conclusion"], "workflow_id": workflow_id, "event": run["event"],
                          "artifact_id": item["id"], "artifact_sha256": item["digest"],
                          "verification_scope": "GITHUB_ARTIFACT_BYTES_AT_RUN",
                          "trusted_workflow": {"path": policy["path"], "sha256": workflow_digest, "branch": branch},
                          "source_reference": f"https://api.github.com/repos/{scope['repository']}/actions/artifacts/{item['id']}"}
            if report["tool"] == "pip-audit":
                source = blobs[next(iter(entry["inputs"]))]
                pins, skipped = ((locked_python_pins(source), []) if entry["scope"] == "resolved_python_lock"
                                 else python_pins(source))
                expected = {name: Version(version) for name, version in (pin.split("==", 1) for pin in pins)}
                audited = {name: Version(version) for name, version in report["audited_versions"].items()}
                if (audited != expected
                        or meta["audit"].get("skipped_count") != len(skipped)):
                    raise ValueError("Python audit does not match the exact verified pins")
                results[entry["id"]]["skipped_count"] = len(skipped)
            else:
                from domain.services.code_quality_service import resolve_npm_advisories

                report["findings"] = resolve_npm_advisories(report, blobs)
            reports.append({**report, "artifact_provenance": provenance, "component_id": entry["id"], "status": status})
            results[entry["id"]]["findings"] = report["findings"]
        current = await read(lambda: self.client.get_workflow_run(owner, repo, run_id))
        current_inventory = await self.artifact_listing(owner, repo, run_id)
        def identity(rows):
            return {entry["id"]: (entry.get("name"), entry.get("digest"), entry.get("expired"))
                    for entry in rows if entry.get("name") in names}

        if (any(current.get(key) != run.get(key) for key in (*fields, "updated_at"))
                or identity(current_inventory) != identity(listing)):
            raise AttemptChanged("Workflow artifacts or attempt changed during verification")
        statuses = {entry["status"] for entry in results.values()}
        complete = statuses == {"complete"} and not discovered["unsupported"] and run["conclusion"] == "success"
        status = ("available" if complete else "partial" if reports else "evidence_expired" if "expired" in statuses
                  else "audit_failed" if "failed" in statuses or run["conclusion"] == "failure" else "audit_unavailable")
        receipt = {"status": status, "components": list(results.values()), "reports": reports,
                   "completed_at": _time(run["updated_at"]), "unsupported": discovered["unsupported"]}
        if len(BSON.encode(receipt)) > 4_000_000:
            raise ValueError("Dependency evidence receipt exceeds storage bounds")
        return receipt

    async def reconcile(self, project, org, *, automatic=False):
        key = {"_id": self.key(project, org)}
        configs = col(CONFIGS)
        state = await configs.find_one(key)
        if not state or not state.get("policy"):
            return await self.discover(project, org)
        now = utcnow()
        if state.get("retry_at") and state["retry_at"].replace(tzinfo=timezone.utc) > now:
            if automatic:
                return None
            raise HTTPException(429, "GitHub synchronization is in backoff. Retry after the time shown.")
        lease = await self.acquire(key)
        try:
            async with asyncio.timeout(240):
                state = await configs.find_one({**key, "lease": lease})
                policy = state["policy"]
                scope, owner, repo, default = await self.scope(project, org)
                if scope["repository_id"] != state["repository_id"] or scope["repository"] != state["repository"]:
                    result = {"status": "workflow_trust_mismatch"}
                else:
                    installation, workflow_id = await self.installed(scope, owner, repo, default, policy)
                    result = {"status": installation, "installation_status": installation}
                    if workflow_id:
                        result.update(await self.reconcile_runs(key["_id"], owner, repo, scope, policy, workflow_id))
                await configs.update_one({**key, "lease": lease}, {
                    "$set": {**result, "last_sync_at": now}, "$unset": {"retry_at": "", "failures": "", "error": ""},
                })
        except (httpx.HTTPError, ValueError, HTTPException, TimeoutError, KeyError, TypeError) as error:
            failure = failure_details(error)
            failures = min(state.get("failures", 0) + 1, 10)
            pause = min(3600, 30 * 2 ** failures)
            if failure["kind"] == "rate_limited":
                retry, reset = failure.get("retry_after"), failure.get("rate_limit_reset")
                if isinstance(retry, str) and retry.isdecimal():
                    pause = max(pause, int(retry))
                if isinstance(reset, str) and reset.isdecimal():
                    pause = max(pause, int(reset) - int(now.timestamp()))
            reason = failure["kind"]
            if isinstance(error, HTTPException) and error.status_code == 403:
                reason = "project_authorization_changed"
            await configs.update_one({**key, "lease": lease}, {"$set": {
                "status": "synchronization_failed", "error": reason, "failures": failures,
                "retry_at": now + timedelta(seconds=min(pause, 86400)), "last_sync_at": now,
            }})
        finally:
            await self.release(key, lease)
        return None if automatic else await self.status(project, org)

    async def reconcile_runs(self, config_id, owner, repo, scope, policy, workflow_id):
        start = (utcnow() - timedelta(days=policy["retention"])).date()
        route = f"workflows/{workflow_id}/runs"
        runs = await pages(lambda page: self.client.dependency_actions(
            owner, repo, route, params={"page": page, "per_page": 100, "created": f">={start.isoformat()}"},
        ), "workflow_runs", 6)
        eligible = sorted((run for run in runs if run.get("head_branch") in policy["branches"]
                           and run.get("event") in TRUSTED_EVENTS
                           and positive(run.get("id")) and positive(run.get("run_attempt"))
                           and isinstance(run.get("head_sha"), str) and SHA.fullmatch(run["head_sha"])),
                          key=lambda run: (run.get("updated_at", ""), run["id"]), reverse=True)
        if not eligible:
            return {"status": "scan_pending"}
        processed, latest = 0, None
        known = {row["workflow_run_id"]: row async for row in col(RECEIPTS).find({
            "config_id": config_id, "policy_identity": policy["identity"],
            "workflow_run_id": {"$in": [run["id"] for run in eligible]},
        }, {"status": 1, "run_attempt": 1, "workflow_run_id": 1})}
        for run in eligible:
            identity = {"_id": f"{config_id}:{policy['identity']}:{run['id']}"}
            stored = known.get(run["id"])
            if stored and stored["run_attempt"] >= run["run_attempt"]:
                latest = latest or stored["status"]
                continue
            if run.get("status") != "completed":
                latest = latest or "scan_running"
                if stored:
                    # Keep older revisions' records, but a rerun supersedes its previous attempt.
                    await col(RECEIPTS).delete_one({**identity, "run_attempt": {"$lt": run["run_attempt"]}})
                continue
            if processed >= 5:
                break
            processed += 1
            try:
                result = await self.receipt(owner, repo, scope, policy, run, workflow_id)
            except AttemptChanged:
                latest = latest or "scan_pending"
                continue
            except (ValueError, HTTPException, TypeError, KeyError, AttributeError) as error:
                result = {"status": "workflow_trust_mismatch" if (
                    isinstance(error, HTTPException) and error.detail == "Pinned workflow digest mismatch"
                ) else "evidence_rejected", "completed_at": _time(run["updated_at"])}
            if not stored or stored["run_attempt"] < run["run_attempt"]:
                await col(RECEIPTS).replace_one(identity, {**identity, **scope, **result,
                    "config_id": config_id, "policy_identity": policy["identity"], "revision": run["head_sha"],
                    "workflow_run_id": run["id"], "run_attempt": run["run_attempt"]}, upsert=True)
            latest = latest or result["status"]
        return {"status": latest or "scan_pending"}

    async def discover(self, project, org):
        scope, owner, repo, default = await self.scope(project, org)
        found = await read(lambda: inventory(self.client, owner, repo, default))
        key = {"_id": self.key(project, org)}
        try:
            await col(CONFIGS).update_one({**key, "policy": {"$exists": False}}, {"$set": {
                **scope, "status": "setup_required", "components": found["components"],
                "unsupported": found["unsupported"], "revision": found["revision"], "discovered_at": utcnow(),
            }}, upsert=True)
        except DuplicateKeyError:
            pass
        return await self.status(project, org)


def unique_findings(reports):
    """Merge repeated advisories across dependency components before existing scoring."""
    groups = {}
    ranks = {"critical": 5, "high": 4, "medium": 3, "low": 2, "info": 1}
    for report in reports:
        component = report["component_id"]
        for item in report["findings"]:
            versions = tuple(sorted({row["version"] for row in item.get("installations", [])}))
            key = (report["tool"], item["package"].casefold(), item.get("id"), item.get("version"), versions)
            if key not in groups:
                groups[key] = {**item, "components": [component],
                               "input_paths": sorted(report["manifests"])}
                continue
            previous = groups[key]
            previous["components"] = sorted({*previous["components"], component})
            previous["input_paths"] = sorted({*previous["input_paths"], *report["manifests"]})
            if "advisory_ids" in item:
                previous["advisory_ids"] = sorted({*previous["advisory_ids"], *item["advisory_ids"]})
            if ranks.get(item.get("severity"), 0) > ranks.get(previous.get("severity"), 0):
                previous["severity"] = item["severity"]
            if "direct" in previous and previous["direct"] != item.get("direct"):
                previous["direct"] = None
            if previous.get("npm_fix") != item.get("npm_fix"):
                previous.pop("npm_fix", None)
    return list(groups.values())


async def retained_npm_remediation(client, owner, repo, report):
    """Read remediation from the same artifact for receipts saved before it was persisted."""
    if report["tool"] != "npm-audit" or report.get("remediation_checked") or not report["findings"]:
        return report
    provenance = report["artifact_provenance"]
    try:
        raw = await client.download_workflow_artifact(owner, repo, provenance["artifact_id"])
        if not hmac.compare_digest(digest(raw), provenance["artifact_sha256"]):
            return report
        native = []
        parse_archive(raw, dependency_reports=native, dependency_metadata={})
        if len(native) != 1 or native[0]["report_sha256"] != report["report_sha256"]:
            return report
        fixes = {item["package"]: item["npm_fix"] for item in native[0]["findings"] if "npm_fix" in item}
        return {**report, "findings": [{**item, "npm_fix": fixes[item["package"]]} if item["package"] in fixes else item
                                       for item in report["findings"]]}
    except (httpx.HTTPError, ValueError, KeyError, AttributeError, TimeoutError):
        # Artifact expiry must not remove already verified dependency measurements.
        return report


async def attach_collected_dependencies(evidence, context, *, client=None, paths=None, include_inputs=False):
    project, org, revision = (context.get(key) for key in ("project_id", "organization_id", "commit_sha"))
    provenance = context.get("source_provenance") or {}
    repository = provenance.get("repository")
    if (not project or not org or not isinstance(revision, str) or not SHA.fullmatch(revision) or not repository
            or provenance.get("method") != "github-contents-v1" or provenance.get("revision") != revision
            or provenance.get("project_id") != project or provenance.get("organization_id") != org):
        return
    key = DependencyCollection.key(project, org)
    config = await col(CONFIGS).find_one({"_id": key, "project_id": project, "organization_id": org})
    if (not config or config.get("repository", "").casefold() != repository.casefold()
            or config.get("installation_status") != "installed" or not config.get("policy")):
        return
    try:
        linked = "/".join(await _repository(project, org))
    except HTTPException:
        return
    if linked.casefold() != repository.casefold():
        return
    policy = config["policy"]
    receipt = await col(RECEIPTS).find_one({
        "config_id": key, "project_id": project, "organization_id": org,
        "repository_id": config["repository_id"], "repository": config["repository"],
        "policy_identity": policy["identity"], "revision": revision, "status": {"$in": ["available", "partial"]},
    }, sort=[("completed_at", -1)])
    if not receipt or not receipt["reports"]:
        return
    try:
        owner, name = linked.split("/")
        reader = client or GitHubClient()
        current = await reader.get_repository(owner, name)
        if current.get("id") != config["repository_id"] or current.get("full_name", "").casefold() != repository.casefold():
            return
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        return
    source_hashes = provenance.get("source_hashes") or {}
    reports = receipt["reports"]
    if any(source_hashes[path] != checksum for report in reports for path, checksum in report["manifests"].items()
           if path in source_hashes):
        return
    from domain.services.dependency_scope import applicable_components, measurement_state

    components = receipt.get("components") or [
        {"id": report["component_id"], "tool": report["tool"], "inputs": report["manifests"], "status": report["status"]}
        for report in reports]
    # Without an explicit analysed scope the caller asked for the repository-wide view.
    applicability = applicable_components(components, receipt.get("unsupported"), paths or [],
                                          repository_scope=paths is None or context.get("coverage_scope") == "repository",
                                          include_inputs=include_inputs)
    applicable = set(applicability["applicable_components"])
    excluded = [report for report in reports if report["component_id"] not in applicable]
    reports = [report for report in reports if report["component_id"] in applicable]
    state = measurement_state(applicability, components, reports)
    statuses = dependency_component_statuses(receipt)
    evidence.security.dependency_scope = {
        **applicability, "state": state,
        "components": [{**item, "applicable": item["id"] in applicable} for item in statuses],
        # Informational only: never scored for this scope.
        "excluded_package_records": sum(len(report["findings"]) for report in excluded),
        "workflow_run_id": receipt.get("workflow_run_id"), "run_attempt": receipt.get("run_attempt"),
    }
    if not reports:
        return
    reports = [await retained_npm_remediation(reader, owner, name, report) for report in reports]
    findings = unique_findings(reports)
    complete = state == "complete"
    if not complete and not findings:
        return
    evidence.security.dependency_vulnerabilities = findings
    evidence.security.dependency_advisory_provenance = {
        **reports[0]["artifact_provenance"], "report_sha256": reports[0]["report_sha256"],
        "scope": "complete" if complete else "partial",
        "components": [item for item in statuses if item["id"] in applicable],
        "applicability_rule": applicability["rule"],
        "reports": [{**report["artifact_provenance"], "report_sha256": report["report_sha256"],
                     "report_path": report["report_path"], "manifests": report["manifests"],
                     "component_id": report["component_id"], "status": report["status"]} for report in reports],
    }
    if complete:
        evidence.supply_metric("dependency-advisories-offline")
        evidence.tools_executed.append("dependency-advisories:github-actions")
    else:
        evidence.tools_executed.append("dependency-advisories:github-actions-partial")


def dependency_component_statuses(receipt):
    return [{**{key: item[key] for key in ("id", "tool", "status", "reason", "artifact_id") if key in item},
             "manifests": list(item.get("inputs", {}))} for item in receipt.get("components", [])]


async def historical_dependency_components(run):
    provenance = run.get("dependency_advisory_provenance") or {}
    if (provenance.get("scope") != "partial" or provenance.get("components")
            or not all(provenance.get(key) for key in ("repository_id", "workflow_run_id", "run_attempt", "artifact_sha256"))):
        return []
    receipt = await col(RECEIPTS).find_one({
        "project_id": run.get("repository_id"), "organization_id": run.get("org_id"),
        "repository_id": provenance["repository_id"], "revision": run.get("commit_sha"),
        "workflow_run_id": provenance["workflow_run_id"], "run_attempt": provenance["run_attempt"],
        "reports.artifact_provenance.artifact_sha256": provenance["artifact_sha256"],
    }, {"_id": 0, "components": 1})
    return dependency_component_statuses(receipt or {})


async def run_dependency_collection():
    if not settings.GITHUB_TOKEN or settings.GITHUB_POLL_INTERVAL_SECONDS <= 0:
        return
    service = DependencyCollection()
    while True:
        try:
            async for linked in col("github_project_configs").find({"org_id": {"$type": "string"}}, {
                "project_id": 1, "org_id": 1,
            }).sort("_id", 1).batch_size(30):
                project, org = linked.get("project_id"), linked["org_id"]
                if not project:
                    continue
                try:
                    state = await col(CONFIGS).find_one({"_id": service.key(project, org)}, {
                        "policy": 1, "discovered_at": 1,
                    })
                    if state and not state.get("policy") and state.get("discovered_at") and (
                        utcnow() - state["discovered_at"].replace(tzinfo=timezone.utc) < timedelta(hours=1)
                    ):
                        continue
                    await asyncio.wait_for(service.reconcile(project, org, automatic=True), 280)
                except (ValueError, httpx.HTTPError, HTTPException, TimeoutError, KeyError, TypeError) as error:
                    logger.info("Dependency collection round deferred: %s", type(error).__name__)
        except Exception as error:
            logger.warning("Dependency collection round failed: %s", type(error).__name__)
        await asyncio.sleep(settings.GITHUB_POLL_INTERVAL_SECONDS)


async def ensure_indexes():
    await col(RECEIPTS).create_index([("config_id", 1), ("policy_identity", 1), ("completed_at", -1)])
    await col(RECEIPTS).create_index([("config_id", 1), ("policy_identity", 1), ("revision", 1), ("completed_at", -1)])
