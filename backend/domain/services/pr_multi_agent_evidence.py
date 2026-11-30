"""Server-only pinned evidence for the internal manual PR workflow."""

import asyncio
import base64
import hashlib
import re
from collections import Counter
from datetime import datetime

import httpx
from fastapi import HTTPException

from core.database import col
from core.permissions import Permission
from domain.models.ai_evidence import GitHubFileEvidenceV1
from domain.models.performance_evidence import canonical_digest
from domain.models.pr_multi_agent import MAX_TEXT_LENGTH
from domain.models.pr_multi_agent import EvidenceReference, Observation, PRScope, PRSnapshot
from domain.services.ai_evidence_service import _repository, _file, MAX_SOURCE_BYTES
from domain.services.ai_run_access import invocation_scope, permissions
from domain.services.auth_service import AuthService
from intelligence.algorithms.discovery.service import discover_sources, source_language
from repositories.user_repository import UserRepository

MAX_FILES = 4
MAX_CI_RUNS = 4


def pr_revisions(pr, repository, number):
    """Reject malformed or mismatched provider metadata before using its revisions."""
    if not isinstance(pr, dict):
        raise HTTPException(409, "PR identity or exact revision could not be established")
    head, base = pr.get("head"), pr.get("base")
    if not isinstance(head, dict) or not isinstance(base, dict) or not isinstance(base.get("repo"), dict):
        raise HTTPException(409, "PR identity or exact revision could not be established")
    revisions = (head.get("sha"), base.get("sha"))
    if (type(pr.get("number")) is not int or pr["number"] != number
            or str(base["repo"].get("full_name", "")).casefold() != repository.casefold()
            or any(not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40}", sha) for sha in revisions)):
        raise HTTPException(409, "PR identity or exact revision could not be established")
    return revisions


class PREvidenceResolver:
    def __init__(self, api):
        self.api = api

    @staticmethod
    async def current_actor(actor):
        identity = actor.get("employee_id") if isinstance(actor, dict) else None
        if not isinstance(identity, str) or not identity:
            raise HTTPException(403, "An authenticated account is required")
        account = await UserRepository().find_by_employee_id(identity)
        if not account or not account.get("is_active", True):
            raise HTTPException(403, "Current account is unavailable")
        user = AuthService._token_payload(account)
        user.update(role=user["organizational_role"], is_admin=user["system_access"] == "ADMIN")
        allowed = permissions(user)
        if user["role"] == "HR" or not {Permission.TRIGGER_AI_EVALUATION, Permission.VIEW_AI_EVALUATION} <= allowed:
            raise HTTPException(403, "Insufficient permissions for manual PR interpretation")
        return user

    async def authorize(self, actor, request):
        user = await self.current_actor(actor)
        scope = await invocation_scope(user, {"project_id": request.project_id})
        owner, repo = await _repository(request.project_id, scope["organization_id"])
        return scope, owner, repo

    async def resolve(self, actor, request):
        async with asyncio.timeout(60):
            access, owner, repo = await self.authorize(actor, request)
            pr = await self.api.client.get_pull_request(owner, repo, request.pr_number)
            repository = owner + "/" + repo
            head, base = pr_revisions(pr, repository, request.pr_number)
            if request.expected_head_sha is not None and request.expected_head_sha != head:
                raise HTTPException(409, "PR identity or exact revision could not be established")
            scope = PRScope(owner_id=access["owner_id"], organization_id=access["organization_id"], project_id=request.project_id,
                            repository=repository, pr_number=request.pr_number, head_sha=head, base_sha=base)
            files = await self.api.client.get_pr_files(owner, repo, request.pr_number)
            if not isinstance(files, list):
                raise HTTPException(409, "Changed-file metadata is unavailable")
            limitations = []
            if pr.get("changed_files") != len(files) or len(files) > MAX_FILES:
                limitations.append("CHANGED_FILE_SCOPE_BOUNDED_OR_INCOMPLETE")
            references, observations = [], []
            for row in files[:MAX_FILES]:
                path = row.get("filename") if isinstance(row, dict) else None
                if not isinstance(path, str) or row.get("status") == "removed" or not source_language(path):
                    limitations.append("UNSUPPORTED_OR_REMOVED_SOURCE")
                    continue
                try:
                    reference = GitHubFileEvidenceV1(kind="github_file", path=path, source_revision=head, content_sha256="0" * 64)
                    initial = await self.api.client.get_file(owner, repo, path, ref=head)
                    if (not isinstance(initial, dict) or type(initial.get("size")) is not int
                            or not 0 <= initial["size"] <= MAX_SOURCE_BYTES or not isinstance(initial.get("content"), str)
                            or len(initial["content"]) > MAX_SOURCE_BYTES * 2):
                        raise ValueError("Bounded source response required")
                    raw = base64.b64decode("".join(initial["content"].split()), validate=True)
                    if len(raw) != initial["size"]:
                        raise ValueError("Source size mismatch")
                    reference = reference.model_copy(update={"content_sha256": hashlib.sha256(raw).hexdigest()})
                    verified = await _file(self.api.client, owner, repo, reference)
                except (HTTPException, ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError):
                    limitations.append("SOURCE_IDENTITY_OR_BYTES_UNAVAILABLE")
                    continue
                evidence = self.reference(scope, "STATIC_SOURCE", f"github://{repository}/{path}@{head}",
                                          verified["content_sha256"])
                references.append(evidence)
                # Bounded, line-addressable source DATA lets specialists review
                # behavior instead of guessing quality from aggregate counts.
                lines = verified["content"].splitlines()
                offset = 0
                excerpts = []
                for _ in range(4):
                    selected, size = [], 0
                    while offset + len(selected) < len(lines):
                        line = lines[offset + len(selected)]
                        if size + len(line) + bool(selected) > MAX_TEXT_LENGTH:
                            break
                        size += len(line) + bool(selected)
                        selected.append(line)
                    if not selected:
                        break
                    excerpt = "\n".join(selected)
                    if excerpt.strip():
                        excerpts.append(self.observation(evidence, f"{path}:{offset + 1}-{offset + len(selected)}",
                                                        "source_excerpt", excerpt))
                    offset += len(selected)
                    if offset == len(lines):
                        break
                if offset < len(lines):
                    limitations.append("SOURCE_EXCERPTS_BOUNDED")
                discovery = await discover_sources({path: verified["content"].removeprefix("\ufeff")}, request.project_id, head)
                if discovery.status != "available":
                    limitations.append("STATIC_DISCOVERY_PARTIAL_OR_UNAVAILABLE")
                if discovery.status != "unavailable":
                    metric = "function_count" if discovery.status == "available" else "retained_function_count"
                    observations.append(self.observation(evidence, path, metric, len(discovery.functions)))
                observations.append(self.observation(evidence, path, "source_bytes", len(raw)))
                kinds = Counter(fact.kind for function in discovery.functions for fact in function.evidence)
                for kind, count in sorted(kinds.items())[:3]:
                    observations.append(self.observation(evidence, path, "static_structure_" + kind, count))
                if len(kinds) > 3:
                    limitations.append("STRUCTURAL_OBSERVATIONS_BOUNDED")
                for function in discovery.functions[:2]:
                    if len(function.qualified_name) > 800:
                        limitations.append("FUNCTION_IDENTITIES_BOUNDED")
                        continue
                    observations.append(self.observation(evidence, f"{path}:{function.line}",
                                                         "declared_function", function.qualified_name))
                if len(discovery.functions) > 2:
                    limitations.append("FUNCTION_IDENTITIES_BOUNDED")
                observations.extend(excerpts)
            await self.quality_observations(scope, references, observations)
            await self.ci_observations(scope, references, observations, limitations)
            await self.workflow_observations(scope, references, observations)
            if len(observations) > 64:
                observations = sorted(observations, key=lambda row: row.metric not in {'source_excerpt', 'static_finding'}
                                      and not row.metric.startswith(('ci_', 'algorithm_', 'release_')))[:64]
                limitations.append('OBSERVATION_SCOPE_BOUNDED')
            latest = await self.api.client.get_pull_request(owner, repo, request.pr_number)
            if pr_revisions(latest, repository, request.pr_number) != (head, base):
                raise HTTPException(409, "PR revision moved during evidence collection")
            unique_limits = tuple(dict.fromkeys(limitations))
            body = {"scope": scope.model_dump(), "references": [ref.model_dump() for ref in references],
                    "observations": [row.model_dump() for row in observations], "limitations": unique_limits}
            return PRSnapshot(snapshot_id=canonical_digest(body), scope=scope, references=tuple(references),
                              observations=tuple(observations), limitations=unique_limits)

    async def workflow_observations(self, scope, references, observations):
        algorithm = await self.algorithm_facts(scope)
        release = await self.release_facts(scope)
        for kind, result in (("ALGORITHM_DECISION", algorithm), ("RELEASE_REVISION", release)):
            if result is None:
                continue
            subject, facts = result
            ref = self.reference(scope, kind, subject, canonical_digest(facts))
            references.append(ref)
            observations.extend(self.observation(ref, subject, metric, value) for metric, value in facts.items())

    async def workflow_evidence_current(self, snapshot):
        pinned = {ref for ref in snapshot.references if ref.kind in {"ALGORITHM_DECISION", "RELEASE_REVISION"}}
        current, observations = [], []
        await self.workflow_observations(snapshot.scope, current, observations)
        return pinned == set(current)

    async def algorithm_facts(self, scope):
        from domain.services.pr_algorithm_intelligence_service import PRAlgorithmIntelligenceService

        user = await self.current_actor({"employee_id": scope.owner_id})
        if Permission.USE_ENGINEERING_INTELLIGENCE not in permissions(user):
            return None
        match = {"project_id": scope.project_id, "organization_id": scope.organization_id,
                 "repository": scope.repository, "pr_number": scope.pr_number,
                 "head_sha": scope.head_sha, "base_sha": scope.base_sha}
        runs = await col("code_quality_runs").find({
            **match, "kind": "pr_algorithm_intelligence", "status": "completed",
            "authority_review_required": {"$ne": True}, "analysis_truncated": {"$ne": True},
        }).sort("created_at", -1).limit(2).to_list(2)
        workflow = PRAlgorithmIntelligenceService(self.api)
        for run in runs:
            approvals = run.get("approved_contracts") or []
            if not approvals or not await workflow.fresh(run):
                continue
            for row in run.get("functions", [])[:64]:
                child_id = row.get("benchmark_run_id")
                if not child_id or row.get("comparison_status") != "completed":
                    continue
                child = await col("algorithm_benchmark_runs").find_one({
                    "run_id": child_id, "project_id": scope.project_id, "status": "completed",
                    "pr_automation.run_id": run["run_id"], "pr_automation.pr_id": run["pr_id"],
                    "pr_automation.repository": scope.repository,
                    "pr_automation.base_sha": scope.base_sha, "pr_automation.head_sha": scope.head_sha,
                    "decision.provenance.organization_id": scope.organization_id,
                })
                compatibility = (child or {}).get("behavioral_compatibility") or {}
                resolution = compatibility.get("contract_resolution") or {}
                contract_ids = resolution.get("contract_ids") or []
                approved_by_id = {entry["contract_id"]: entry["payload_fingerprint"] for entry in approvals}
                if (compatibility.get("phase1_eligible") is not True
                        or compatibility.get("status") != "COMPATIBLE_WITHIN_TESTED_CONTRACT"
                        or resolution.get("status") != "APPROVED" or not contract_ids
                        or any(contract_id not in approved_by_id or approved_by_id[contract_id] != resolution.get("fingerprint")
                               for contract_id in contract_ids)):
                    continue
                decision = child.get("decision") or {}
                revision = decision.get("revision_id")
                if not isinstance(revision, str) or not re.fullmatch(r"DEC-[0-9a-f]{32}", revision):
                    continue
                facts = {"algorithm_verified_decision": revision, "algorithm_approval_manifest": canonical_digest(approvals),
                         "algorithm_tested_compatibility": compatibility["status"],
                         "algorithm_contract_fingerprint": resolution["fingerprint"],
                         "algorithm_unverified_constraint_count": len(decision.get("unverified_requirements") or []),
                         "algorithm_benchmark_digest": canonical_digest({"results": child.get("results", []),
                             "compatibility": compatibility, "decision": decision})}
                for metric, value in {
                    "algorithm_task_suitability": (decision.get("task_suitability") or {}).get("status"),
                    "algorithm_time_estimate": (row.get("complexity") or {}).get("time_complexity"),
                    "algorithm_space_estimate": (row.get("complexity") or {}).get("space_complexity"),
                }.items():
                    if isinstance(value, str) and value.strip() and len(value) <= MAX_TEXT_LENGTH:
                        facts[metric] = value
                return f"{run['run_id']}/{child_id}", facts
        return None

    async def release_facts(self, scope):
        from api.routes.releases import visible_candidate
        from core.config import settings
        from domain.services import release_management as releases

        if not settings.RELEASE_MANAGEMENT_ENABLED:
            return None
        try:
            user = await self.current_actor({"employee_id": scope.owner_id})
            if await releases.authorize(scope.project_id, user) != scope.organization_id:
                return None
            active = await releases.environment(scope.project_id, scope.organization_id)
            if not active.get("active_release"):
                return None
            row, revision = await visible_candidate(scope.project_id, scope.organization_id, active["active_release"], user)
        except HTTPException as exc:
            if exc.status_code in {403, 404}:
                return None
            raise
        manifest = revision["manifest"]
        if (manifest.get("project_id") != scope.project_id or manifest.get("organization_id") != scope.organization_id
                or manifest.get("repository") != scope.repository or revision["superseded"]
                or not any(pr.get("number") == scope.pr_number and pr.get("head_sha") == scope.head_sha
                           for pr in manifest.get("pull_requests", []))):
            return None
        view = await releases.detail(row, revision, include_history=False)
        return f"{view['id']}/{view['version']}", {
            "release_manifest_digest": view["manifest_digest"], "release_evidence_digest": view["evidence_digest"],
            "release_review_state": view["state"], "release_observed_deployment": view["deployment"]["status"],
            "release_target": manifest["target_sha"],
            "release_blocker_count": len(view["blockers"]),
            "release_combined_qa": view["evidence"]["qa"]["status"],
            "release_qa_review_current": bool((view["qa_verification"] or {}).get("is_current")),
            "release_decision_current": bool((view["release_decision"] or {}).get("is_current")),
        }

    async def quality_observations(self, scope, references, observations):
        run = await col('code_quality_runs').find_one({'repository_id': scope.project_id, 'commit_sha': scope.head_sha,
            'status': 'completed', 'execution_provenance.method': 'quality-snapshot-v1',
            'execution_provenance.organization_id': scope.organization_id,
            'execution_provenance.repository': scope.repository}, sort=[('created_at', -1)])
        if not run:
            return
        provenance = run.get('execution_provenance') or {}
        findings = await col('code_quality_findings').find({'run_id': run['run_id']}).limit(8).to_list(8)
        from intelligence.quality_engine import snapshot_context_diagnostic
        for finding in findings:
            if snapshot_context_diagnostic(finding.get("source_tool"), finding.get("rule_id")):
                continue
            if finding.get('repository_id') != scope.project_id or any(
                    key in finding and finding[key] != scope.organization_id for key in ('org_id', 'organization_id')):
                continue
            path = finding.get('file_path')
            source = next((r for r in references if r.kind == 'STATIC_SOURCE'
                           and r.source_reference == f'github://{scope.repository}/{path}@{scope.head_sha}'), None)
            if (source is None or provenance.get('source_hashes', {}).get(path) != source.content_sha256
                    or finding.get('source_tool') not in run.get('tools_executed', [])
                    or type(finding.get('line_number')) is not int):
                continue
            statement = f"{finding.get('rule_id')}: {str(finding.get('message', ''))[:500]}"
            observations.append(self.observation(source, f"{path}:{finding['line_number']}", 'static_finding', statement))

    @staticmethod
    def reference(scope, kind, source, digest):
        identity = canonical_digest([scope.model_dump(), kind, source, digest])
        return EvidenceReference(evidence_id=identity, scope=scope, kind=kind, source_reference=source, content_sha256=digest,
            method={"STATIC_SOURCE": "github-blob-and-static-discovery-v1", "CI_SUBMISSION": "scoped-ci-submission-v1",
                    "ALGORITHM_DECISION": "scoped-algorithm-decision-v1", "RELEASE_REVISION": "scoped-release-revision-v1"}[kind],
            verification_scope={"STATIC_SOURCE": "SOURCE_IDENTITY_AND_BYTES", "CI_SUBMISSION": "LOCAL_RECORDED_SUBMISSION",
                                "ALGORITHM_DECISION": "APPROVED_CONTRACT_BENCHMARK",
                                "RELEASE_REVISION": "VERIFIED_RELEASE_MANIFEST"}[kind])

    @staticmethod
    def observation(reference, subject, metric, value):
        return Observation(observation_id=canonical_digest([reference.evidence_id, subject, metric, value]),
                           evidence_id=reference.evidence_id, subject=subject, metric=metric, value=value)

    async def ci_observations(self, scope, references, observations, limitations):
        from domain.services.task_delivery_service import verified_report_artifact

        repository = {"$regex": "^" + re.escape(scope.repository) + "$", "$options": "i"}
        configured = await col("qa_ci_configs").find_one({"project_id": scope.project_id, "repository": repository, "enabled": True})
        if not configured or any(key in configured and configured[key] != scope.organization_id for key in ("org_id", "organization_id")):
            limitations.append("REGISTERED_QA_SOURCE_UNAVAILABLE")
            return
        rows = await col("test_runs").find({"project_id": scope.project_id, "repository": repository,
            "artifact_provenance.revision_kind": {"$ne": "pr_base"},
            "quality_import_active": {"$ne": False},
            "commit_sha": scope.head_sha, "pr_number": scope.pr_number}, {"_id": 0}).sort("received_at", -1).limit(MAX_CI_RUNS + 1).to_list(MAX_CI_RUNS + 1)
        if len(rows) > MAX_CI_RUNS:
            limitations.append("CI_SUBMISSION_SCOPE_BOUNDED")
        for row in rows[:MAX_CI_RUNS]:
            counts = [row.get(key) for key in ("tests_run", "tests_passed", "tests_failed", "tests_skipped")]
            try:
                received = datetime.fromisoformat(row.get("received_at", ""))
                if (received.utcoffset() is None or row.get("source") != "github_actions"
                        or any(key in row and row[key] != scope.organization_id for key in ("org_id", "organization_id"))
                        or not re.fullmatch(r"[a-f0-9]{64}", row.get("id", ""))
                        or not isinstance(row.get("workflow_run_id"), str) or not row["workflow_run_id"]
                        or type(row.get("run_attempt")) is not int or row["run_attempt"] < 1
                        or any(type(value) is not int or not 0 <= value <= 1_000_000_000 for value in counts)
                        or counts[0] == 0 or sum(counts[1:]) != counts[0] or row.get("status") not in {"passed", "failed"}
                        or row["status"] == "passed" and counts[2] != 0):
                    raise ValueError("Incomplete revision-linked submission")
                digest = canonical_digest(row)
            except (ValueError, TypeError):
                limitations.append("INCOMPLETE_CI_SUBMISSION")
                continue
            reference = self.reference(scope, "CI_SUBMISSION", "test_runs/" + row["id"], digest)
            references.append(reference)
            for key, value in zip(("ci_reported_total_tests", "ci_reported_passed_tests", "ci_reported_failed_tests", "ci_reported_skipped_tests"), counts):
                observations.append(self.observation(reference, "test_runs/" + row["id"], key, value))
            artifact = verified_report_artifact(row, scope.repository)
            if (artifact and row.get("organization_id") == scope.organization_id
                    and artifact.get("revision_kind") == "pr_head"
                    and re.fullmatch(r"[1-9][0-9]{0,18}", row["workflow_run_id"])):
                subject = f"GitHub Actions run {row['workflow_run_id']}, attempt {row['run_attempt']}"
                observations.append(self.observation(reference, subject, "ci_verified_artifact",
                    f"Artifact {artifact['artifact_id']}, SHA-256 {artifact['artifact_sha256']}"))
                conclusion = artifact.get("workflow_conclusion")
                if conclusion in ("success", "failure", "cancelled", "timed_out", "neutral", "skipped",
                                  "action_required", "startup_failure", "stale"):
                    observations.append(self.observation(reference, subject, "ci_workflow_conclusion", conclusion))
            limitations.append("CI_COUNTS_ARE_RECORDED_SUBMISSIONS_NOT_INDEPENDENT_EXECUTION_PROOF")
