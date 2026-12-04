"""
CodeQualityService — Multi-language code analysis orchestrator.

Uses the NEW intelligence/analyzers/* plugin-based system for comprehensive
code quality analysis across multiple programming languages.
"""

import json
import re
import time
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

from intelligence.evidence.models import (
    AnalysisLevelEnum,
    AnalysisQuality,
    CodeQualityEvidence,
)
from intelligence.analyzers.language_detector import LanguageDetector
from intelligence.analyzers.registry import get_analyzers_for_profile
from domain.models.project_code_config import ProjectCodeConfig


def coverage_eligible(path, source):
    from pathlib import PurePosixPath
    from intelligence.algorithms.discovery.service import source_language

    parts = PurePosixPath(path.lower()).parts
    name = parts[-1]
    return (source_language(path) is not None and not name.endswith((".pyi", ".d.ts"))
            and not {"test", "tests", "__tests__", "spec", "specs", "__mocks__"}.intersection(parts[:-1])
            and name != "conftest.py" and not name.startswith("test_")
            and not name.endswith("_test.py") and not re.search(r"\.(?:test|spec|config)\.[^.]+$", name)
            and (source is None or bool(source.strip())))


async def attach_imported_coverage(evidence, paths, context):
    """Use complete, unambiguous coverage from one verified workflow attempt."""
    from core.database import col
    from domain.services.actions_report_import import QUALITY_BASE_SOURCE, quality_workflow_policy
    from intelligence.algorithms.discovery.service import QUALITY_CONTEXT_MANIFESTS
    from repositories.pr_repository import PRRepository

    project, org, revision = (context.get(key) for key in ("project_id", "organization_id", "commit_sha"))
    repository = context["source_provenance"]["repository"]
    if not org or not paths:
        return
    testing = evidence.testing
    dependency_pending = "dependency-advisories-offline" in evidence.tools_skipped
    if dependency_pending:
        from domain.services.dependency_collection import attach_collected_dependencies

        await attach_collected_dependencies(evidence, context, paths=paths)
    path, digests, branches, required = quality_workflow_policy()
    if not branches:
        if "coverage" in evidence.tools_skipped:
            testing.coverage_unavailable_reason = "missing_trust_configuration"
        return
    scope = {"project_id": project, "organization_id": org, "repository": repository, "commit_sha": revision,
             "source": {"$in": ["github_actions", QUALITY_BASE_SOURCE]}, "quality_import_active": {"$ne": False}}
    newer_attempts = {}
    rejected = set()

    async def verified(report):
        provenance = report.get("artifact_provenance") or {}
        run, attempt = provenance.get("workflow_run_id"), provenance.get("run_attempt")
        repository_id = provenance.get("repository_id")
        workflow = provenance.get("trusted_workflow") or {}
        if provenance.get("repository") != repository or provenance.get("commit_sha") != revision:
            rejected.add("revision_mismatch")
            return False
        if not workflow:
            rejected.add(provenance.get("quality_trust_status") or "imported_but_untrusted")
            return False
        if workflow.get("path") != path or workflow.get("branch") not in branches:
            rejected.add("workflow_identity_mismatch")
            return False
        if workflow.get("sha256") not in digests:
            rejected.add("workflow_digest_mismatch")
            return False
        if not (provenance.get("verification_scope") == "GITHUB_ARTIFACT_BYTES_AT_RUN"
                and re.fullmatch(r"[a-f0-9]{64}", str(provenance.get("artifact_sha256")))
                and re.fullmatch(r"[a-f0-9]{64}", str(report.get("report_sha256")))
                and all(type(v) is int and v > 0 for v in (repository_id, run, attempt))):
            rejected.add("imported_but_untrusted")
            return False
        key = (repository_id, run, attempt)
        if key not in newer_attempts:
            newer_attempts[key] = (
                await col("webhook_events").find_one({
                    **PRRepository._project_scope([project], org),
                    "source": "github", "event_type": "workflow_run", "payload.repository.id": repository_id,
                    "payload.workflow_run.head_sha": revision, "payload.workflow_run.id": run,
                    "payload.workflow_run.run_attempt": {"$gt": attempt},
                }, {"_id": 1}) is not None
                or await col("test_runs").find_one({
                    **scope, "artifact_provenance.workflow_run_id": run, "artifact_provenance.run_attempt": {"$gt": attempt},
                }, {"_id": 1}) is not None
            )
        if newer_attempts[key]:
            rejected.add("superseded_workflow_attempt")
            return False
        return True

    collection = col("test_runs")
    if 0 < len(required) <= 20:
        await attach_imported_test_counts(evidence, collection, scope, required, verified)
    if (dependency_pending and not context.get("source_diagnostics")
            and not evidence.security.dependency_advisory_provenance):
        manifests = {path: digest for path, digest in context["source_provenance"].get("source_hashes", {}).items()
                     if path.rsplit("/", 1)[-1] in QUALITY_CONTEXT_MANIFESTS - {"tsconfig.json"}}
        if context.get("coverage_scope") != "repository":
            manifests = governing_manifests(manifests, paths)
        if manifests:
            await attach_imported_advisories(evidence, collection, scope, manifests, verified,
                                             context.get("source_files", {}))
    if "coverage" not in evidence.tools_skipped:
        return
    rejected.clear()
    selected = {path for path in paths if coverage_eligible(path, context.get("source_files", {}).get(path))}
    if not selected:
        testing.coverage_unavailable_reason = "no_eligible_application_sources"
        return
    rows = await collection.find(
        {**scope, "$or": [{"quality_coverage_files": {"$exists": True}},
                         {"quality_coverage_components": {"$exists": True}}]},
        {"_id": 0, "artifact_provenance": 1, "reported_coverage": 1, "quality_coverage_files": 1,
         "quality_coverage_components": 1},
    ).limit(51).to_list(51)
    if len(rows) > 50:
        testing.coverage_unavailable_reason = "coverage_evidence_limit"
        return
    groups = {}
    for row in rows:
        components = list(row.get("quality_coverage_components") or [])
        if row.get("quality_coverage_files"):
            report = row.get("reported_coverage") or {}
            if row.get("artifact_provenance", {}).get("artifact_id") != report.get("artifact_provenance", {}).get("artifact_id"):
                continue  # Historical cross-suite fallback.
            components.append(row)
        for component in components:
            report = component.get("reported_coverage") or {}
            if not await verified(report):
                continue
            provenance = report["artifact_provenance"]
            if provenance.get("workflow_conclusion") != "success":
                rejected.add("unsuccessful_workflow")
                continue
            files = {}
            for entry in component["quality_coverage_files"]:
                file, covered, total = (entry.get(key) for key in ("path", "covered", "statements"))
                if (not isinstance(file, str) or file in files or type(covered) is not int or type(total) is not int
                        or not 0 <= covered <= total <= 100000000):
                    break
                files[file] = (covered, total)
            else:
                group = (provenance["repository_id"], provenance["workflow_run_id"], provenance["run_attempt"])
                identity = (provenance.get("artifact_id"), provenance["artifact_sha256"], report["report_sha256"])
                groups.setdefault(group, {})[identity] = (files, report)

    complete, partial = [], []
    ambiguous = False
    for group in groups.values():
        seen, breakdown = set(), []
        for files, report in group.values():
            if seen.intersection(files):
                ambiguous = True
                break
            seen.update(files)
            measured_paths = sorted(selected.intersection(files))
            if not measured_paths:
                continue
            covered, total = map(sum, zip(*(files[file] for file in measured_paths)))
            breakdown.append({**report["artifact_provenance"], "report_sha256": report["report_sha256"],
                              "report_path": report["report_path"], "test_suite": report.get("test_suite"),
                              "measurement_unit": report.get("measurement_unit", "executable_statements"),
                              "paths": measured_paths, "covered_count": covered, "measured_count": total})
        else:
            if not breakdown:
                continue
            measured = seen.intersection(selected)
            covered = sum(item["covered_count"] for item in breakdown)
            total = sum(item["measured_count"] for item in breakdown)
            units = {item["measurement_unit"] for item in breakdown}
            coverage = {**breakdown[0], "paths": sorted(measured), "covered_lines": covered, "statement_lines": total,
                        "covered_count": covered, "measured_count": total,
                        "measurement_unit": next(iter(units)) if len(units) == 1 else "mixed",
                        "scope": context.get("coverage_scope", "selected_files"), "components": breakdown,
                        "aggregation_method": "count_weighted" if len(breakdown) > 1 else "single_report",
                        "unmeasured_paths": sorted(selected - measured)}
            (complete if total and selected <= seen and not context.get("coverage_scope_incomplete") else partial).append(coverage)
    if len(complete) > 1 or ambiguous or (not complete and len(partial) > 1):
        testing.coverage_unavailable_reason = "ambiguous_coverage_evidence"
    elif complete:
        provenance = complete[0]
        testing.coverage_percentage = 100 * provenance["covered_count"] / provenance["measured_count"]
        testing.coverage_status = "reported"
        testing.coverage_unavailable_reason = None
        testing.coverage_provenance = provenance
        evidence.supply_metric("coverage")
        evidence.tools_executed.append("coverage:github-actions")
    elif groups:
        testing.coverage_status = "partial"
        testing.coverage_unavailable_reason = "incomplete_measurement_scope"
        if partial:
            testing.coverage_provenance = partial[0]
    else:
        testing.coverage_unavailable_reason = ", ".join(sorted(rejected)) or "no_import_for_revision"


async def attach_imported_test_counts(evidence, collection, scope, required, verified):
    # The verifier permits explicitly configured unsuffixed names on the first attempt.
    rows = await collection.find({**scope, "artifact_provenance.trusted_workflow": {"$exists": True}},
                                 {"_id": 0, "artifact_provenance": 1, "test_suite": 1, "report_path": 1,
                                  "report_sha256": 1, "tests_run": 1, "tests_passed": 1,
                                  "tests_failed": 1, "tests_skipped": 1}).limit(51).to_list(51)
    if len(rows) > 50:
        return
    attempts = {}
    count_fields = ("tests_run", "tests_passed", "tests_failed", "tests_skipped")
    for row in rows:
        if not await verified(row):
            continue
        p = row["artifact_provenance"]
        run, attempt = p.get("workflow_run_id"), p.get("run_attempt")
        artifact_name, _, report_path = str(row.get("test_suite")).partition("/")
        suffix = f"-{run}-{attempt}"
        if (type(run) is not int or run <= 0 or type(attempt) is not int or attempt <= 0
                or (attempt != 1 and not artifact_name.endswith(suffix)) or report_path != row.get("report_path")):
            continue
        suite = artifact_name.removesuffix(suffix) + "/" + report_path
        if suite in required:
            attempts.setdefault((run, attempt), []).append((suite, row))
    if not attempts:
        return
    run, attempt = max(attempts)
    current = attempts[(run, attempt)]
    observed = {suite for suite, _ in current}
    if len(current) != len(observed):
        return
    if len({row["artifact_provenance"]["repository_id"] for _, row in current}) != 1:
        return
    if len({row["report_sha256"] for _, row in current}) != len(current):
        return
    counts = [tuple(row.get(key) for key in count_fields) for _, row in current]
    if any(any(type(value) is not int or value < 0 for value in count)
           or not 0 < count[0] == sum(count[1:]) for count in counts):
        return
    testing = evidence.testing
    testing.total_tests, testing.passed_tests, testing.failed_tests, testing.skipped_tests = map(sum, zip(*counts))
    missing = sorted(required - observed)
    testing.test_count_provenance = {
        **{key: scope[key] for key in ("project_id", "organization_id", "repository", "commit_sha")},
        "source": "github_actions",
        "scope": "partial_published_ci_suites" if missing else "required_published_ci_suites",
        "missing_suites": missing,
        "workflow_run_id": run, "run_attempt": attempt,
        "reports": [{"suite": suite, "report_sha256": row["report_sha256"],
                     "artifact_sha256": row["artifact_provenance"]["artifact_sha256"]} for suite, row in sorted(current)]}
    evidence.tools_executed.append("junit:github-actions")
    if not missing:
        evidence.supply_metric("pytest")


def governing_manifests(manifests, paths):
    """Manifests whose directories govern the analysed paths (nearest-manifest-v1).

    Each manifest directory and ecosystem is treated as one candidate component.
    """
    from domain.services.dependency_scope import applicable_components, input_ecosystem

    groups = {}
    for path in manifests:
        ecosystem = input_ecosystem(path)
        directory = path.rsplit("/", 1)[0] if "/" in path else ""
        if ecosystem:
            groups.setdefault((ecosystem, directory), []).append(path)
    components = [{"id": f"{ecosystem}:{directory}", "tool": "pip-audit" if ecosystem == "python" else "npm-audit",
                   "inputs": {path: manifests[path] for path in group}}
                  for (ecosystem, directory), group in sorted(groups.items())]
    applicable = set(applicable_components(components, [], paths)["applicable_components"])
    return {path: digest for component in components if component["id"] in applicable
            for path, digest in component["inputs"].items()}


def _pip_audit_covers_inputs(report, sources):
    from packaging.requirements import InvalidRequirement, Requirement
    from packaging.utils import canonicalize_name
    from packaging.version import InvalidVersion, Version

    audited = report.get("audited_versions")
    if not isinstance(audited, dict):
        return False
    try:
        for path in report["manifests"]:
            for line in sources[path].splitlines():
                entry = re.split(r"\s+#", line.strip(), maxsplit=1)[0]
                if not entry or entry.startswith("#"):
                    continue
                requirement = Requirement(entry)
                # The workflow target environment and direct URL identity are not recorded.
                if requirement.marker or requirement.url:
                    return False
                version = Version(audited[canonicalize_name(requirement.name)])
                if not requirement.specifier.contains(version, prereleases=True):
                    return False
    except (InvalidRequirement, InvalidVersion, KeyError, TypeError):
        return False
    return True


async def attach_imported_advisories(evidence, collection, scope, manifests, verified, sources):
    rows = await collection.find(
        {**scope, "$or": [{"quality_dependency_report": {"$exists": True}},
                         {"quality_dependency_reports": {"$exists": True}}]},
        {"_id": 0, "quality_dependency_report": 1, "quality_dependency_reports": 1},
    ).limit(51).to_list(51)
    if len(rows) > 50:
        return
    groups = {}
    for row in rows:
        reports = row.get("quality_dependency_reports") or []
        if row.get("quality_dependency_report"):
            reports = [*reports, row["quality_dependency_report"]]
        for report in reports:
            claimed = report.get("manifests") or {}
            if not claimed or any(manifests.get(path) != digest for path, digest in claimed.items()):
                continue
            if report.get("tool") == "pip-audit" and not _pip_audit_covers_inputs(report, sources):
                continue
            if not await verified(report):
                continue
            p = report["artifact_provenance"]
            if p.get("workflow_conclusion") == "success":
                group = (p["repository_id"], p["workflow_run_id"], p["run_attempt"])
                groups.setdefault(group, {})[(p.get("artifact_id"), p["artifact_sha256"], report["report_sha256"])] = report
    complete = []
    for group in groups.values():
        seen = set()
        for report in group.values():
            if seen.intersection(report["manifests"]):
                break
            seen.update(report["manifests"])
        else:
            if seen == manifests.keys():
                complete.append(list(group.values()))
    if len(complete) != 1:
        return
    reports = complete[0]
    findings = []
    for report in reports:
        if report.get("tool") != "npm-audit":
            findings.extend(report["findings"])
            continue
        try:
            findings.extend(resolve_npm_advisories(report, sources))
        except (KeyError, AttributeError, ValueError, TypeError):
            return
    evidence.security.dependency_vulnerabilities = findings
    evidence.security.dependency_advisory_provenance = {
        **reports[0]["artifact_provenance"], "report_sha256": reports[0]["report_sha256"],
        "report_path": reports[0]["report_path"], "manifests": manifests,
        "reports": [{**report["artifact_provenance"], "report_sha256": report["report_sha256"],
                     "report_path": report["report_path"], "manifests": report["manifests"]} for report in reports],
    }
    evidence.supply_metric("dependency-advisories-offline")
    evidence.tools_executed.append("dependency-advisories:github-actions")


def resolve_npm_advisories(report, sources):
    lock = next(path for path in report["manifests"] if path.rsplit("/", 1)[-1] == "package-lock.json")
    packages = json.loads(sources[lock])["packages"]
    if not isinstance(packages, dict):
        raise ValueError("A resolved npm lock inventory is required")
    findings = []
    for item in report["findings"]:
        installations = []
        for node in item["nodes"]:
            package = packages[node]
            version = package["version"]
            name = package.get("name", node.rsplit("node_modules/", 1)[-1])
            if name != item["package"] or not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9.+-]{1,180}", version):
                raise ValueError("npm report does not match the locked package version")
            installations.append({"path": node, "version": version})
        findings.append({**item, "installations": installations})
    return findings


class CodeQualityService:
    """
    Orchestrates multi-language code quality analysis using the unified
    analyzer registry system.
    """

    def __init__(self):
        self._detector = LanguageDetector()

    async def analyze_pr(
        self, changed_files, pr_context, project_config=None, deep_analysis=False,
    ) -> CodeQualityEvidence:
        # Discovery is deterministic, model-independent, and preserved even if
        # unrelated quality tools fail. No benchmark jobs are submitted here.
        discovery = await self.discover_functions(changed_files, pr_context)
        evidence = await self._analyze_quality_pr(changed_files, pr_context, project_config, deep_analysis)
        evidence.function_discovery = discovery
        return evidence

    async def discover_functions(self, changed_files, pr_context):
        from intelligence.algorithms.discovery.service import (
            QUALITY_CONTEXT_MANIFESTS, discover_repository, discover_sources,
        )
        from intelligence.evidence.function_purpose import FunctionDiscovery

        repository_id = pr_context.get("project_id") or pr_context.get("repository_id") or "unknown"
        revision = pr_context.get("commit_sha")
        try:
            if isinstance(pr_context.get("source_files"), dict):
                sources = pr_context["source_files"]
                if pr_context.get("source_provenance"):
                    sources = {path: source for path, source in sources.items()
                               if path.rsplit("/", 1)[-1] not in QUALITY_CONTEXT_MANIFESTS}
                return await discover_sources(sources, repository_id, revision,
                                              pr_context.get("source_diagnostics", []))
            return await discover_repository(pr_context.get("repo_path"), repository_id, revision, changed_files)
        except Exception:
            logger.exception("Function discovery could not complete")
            return FunctionDiscovery(status="unavailable", source_revision=revision,
                                     diagnostics=[{"kind": "discovery_unavailable"}])

    @staticmethod
    def _scan_key_files(evidence, changed_files, repo_path):
        """Scan key files (.pem, id_rsa, ...) once; no language analyzer sees them."""
        from intelligence.analyzers.common.secrets_scanner import key_files, scan_secrets
        from intelligence.evidence.models import SeverityEnum
        keys = key_files(changed_files)
        if not keys:
            return
        try:
            found = scan_secrets(keys, repo_path)
        except Exception:
            logger.exception("Key-file secret scan failed")
            evidence.analysis_quality.degrade("security", "key-file-scan-failed")
            return
        security = evidence.security
        evidence.static_findings.extend(found)
        security.findings.extend(found)
        security.hardcoded_secrets.extend({"file": f.file_path, "line": f.line_number, "type": f.rule_id}
                                          for f in found)
        security.critical_count += sum(f.severity == SeverityEnum.CRITICAL for f in found)
        security.high_count += sum(f.severity == SeverityEnum.HIGH for f in found)
        security.medium_count += sum(f.severity == SeverityEnum.MEDIUM for f in found)

    async def _analyze_quality_pr(
        self,
        changed_files: list[str],
        pr_context: Dict[str, Any],
        project_config: Optional[ProjectCodeConfig] = None,
        deep_analysis: bool = False,
    ) -> CodeQualityEvidence:
        """
        Run unified analyzer system and return CodeQualityEvidence.

        Args:
            changed_files: List of file paths changed in the PR
            pr_context: PR metadata (project_id, pr_number, commit_sha, etc.)
            project_config: Optional per-project config; uses defaults if None
            deep_analysis: If True, runs all analyzers; False = fast checks only

        Returns:
            CodeQualityEvidence from unified analyzer system
        """
        repo_id = pr_context.get("project_id", "")
        repo_path = pr_context.get("repo_path")

        start = time.monotonic()

        try:
            # Detect primary language and get appropriate analyzers
            profile = self._detector.detect_from_files(changed_files)
            from pathlib import Path
            if not repo_path or not Path(repo_path).is_dir():
                if pr_context.get("source_provenance"):
                    from integrations.worker_broker import quality_runner
                    try:
                        selected = [path for path in changed_files if path in pr_context["source_files"]
                                    and Path(path).suffix.lower() in {".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}]
                        if not selected:
                            return CodeQualityEvidence(repository_id=repo_id, commit_sha=pr_context.get("commit_sha"),
                                primary_language=profile.primary_language, detected_languages=profile.detected_languages,
                                tools_skipped=["quality-tools:selected-source-unavailable"],
                                analysis_quality=AnalysisQuality(level=AnalysisLevelEnum.INFERRED_ONLY, confidence=0,
                                    reason="No selected supported file was available in the verified revision."))
                        isolated = await quality_runner().analyze(selected, pr_context)
                        selected_profile = self._detector.detect_from_files(selected)
                        isolated.detected_languages = selected_profile.detected_languages
                        isolated.primary_language = selected_profile.primary_language
                        if len(selected) != len(changed_files):
                            isolated.tools_skipped.append("quality-tools:some-selected-source-unavailable-or-unsupported")
                        if pr_context.get("source_diagnostics"):
                            isolated.tools_skipped.append("snapshot-context-incomplete")
                            isolated.analysis_quality.degrade("source", "snapshot-context-incomplete")
                    except Exception as error:
                        logger.warning("Isolated quality tools unavailable (%s)", type(error).__name__)
                        return CodeQualityEvidence(repository_id=repo_id, pr_number=pr_context.get("pr_number"),
                            commit_sha=pr_context.get("commit_sha"), primary_language=profile.primary_language,
                            tools_skipped=["quality-worker:unavailable"],
                            analysis_quality=AnalysisQuality(level=AnalysisLevelEnum.INFERRED_ONLY, confidence=0.1,
                                reason="Isolated quality analysis could not complete. Build samanvaya-quality:3 from backend/quality_worker/Dockerfile; check Docker and pinned source availability."))
                    try:
                        coverage_context = {**pr_context, "coverage_scope_incomplete": (
                            pr_context.get("coverage_scope_incomplete") or len(selected) != len(changed_files)
                        )}
                        await attach_imported_coverage(isolated, selected, coverage_context)
                    except Exception as error:
                        logger.warning("Imported coverage unavailable (%s)", type(error).__name__)
                    return isolated
                return CodeQualityEvidence(
                    repository_id=repo_id, pr_number=pr_context.get("pr_number"),
                    commit_sha=pr_context.get("commit_sha"), primary_language=profile.primary_language,
                    detected_languages=profile.detected_languages,
                    tools_skipped=["quality-tools:repository-worktree-unavailable"],
                    analysis_quality=AnalysisQuality(level=AnalysisLevelEnum.INFERRED_ONLY, confidence=0.1,
                        reason="Quality tools require a local repository worktree; source snapshots support static purpose discovery only."),
                )
            from intelligence.algorithms.discovery.service import safe_relative_path
            root = Path(repo_path).resolve()
            available_files, missing_files = [], []
            for path in changed_files:
                absolute = (root / path).resolve()
                if safe_relative_path(path) and absolute.is_relative_to(root) and absolute.is_file():
                    # Verify accessibility and, when a revision snapshot exists,
                    # that local source is actually that snapshot's content.
                    try:
                        with absolute.open("rb") as handle:
                            content = handle.read(200_001)
                        if len(content) > 200_000:
                            raise ValueError("Source exceeds analysis bound")
                        snapshots = pr_context.get("source_files")
                        if isinstance(snapshots, dict) and (
                            path not in snapshots or content.decode("utf-8-sig") != snapshots[path]
                        ):
                            raise ValueError("Local source differs from the supplied revision snapshot")
                    except (OSError, UnicodeError, ValueError):
                        missing_files.append(path)
                        continue
                    available_files.append(path)
                else:
                    missing_files.append(path)
            changed_files = available_files
            if not changed_files:
                return CodeQualityEvidence(
                    repository_id=repo_id, commit_sha=pr_context.get("commit_sha"),
                    primary_language=profile.primary_language, detected_languages=profile.detected_languages,
                    tools_skipped=["quality-tools:selected-source-unavailable"],
                    analysis_quality=AnalysisQuality(level=AnalysisLevelEnum.INFERRED_ONLY, confidence=0.1,
                        reason="None of the selected files is available within the repository worktree."),
                )
            analyzers = get_analyzers_for_profile(profile)

            if not analyzers:
                # No analyzer available for this language
                aq = AnalysisQuality(
                    level=AnalysisLevelEnum.INFERRED_ONLY,
                    confidence=0.2,
                    reason=f"No analyzer available for languages: {profile.detected_languages}",
                )
                return CodeQualityEvidence(
                    repository_id=repo_id,
                    pr_number=pr_context.get("pr_number"),
                    commit_sha=pr_context.get("commit_sha"),
                    primary_language=profile.primary_language,
                    detected_languages=profile.detected_languages,
                    analysis_quality=aq,
                    analysis_duration_ms=(time.monotonic() - start) * 1000,
                )

            # Run ALL detected language analyzers and MERGE results
            # Filter files per language to avoid wasting work
            from intelligence.evidence.merger import EvidenceMerger
            from intelligence.analyzers.language_detector import filter_files_for_language
            
            evidence_list = []
            for lang, analyzer in analyzers.items():
                # Filter to only files relevant to this language
                lang_files = filter_files_for_language(changed_files, lang)
                
                if not lang_files:
                    logger.info(f"No {lang} files found, skipping analyzer")
                    continue
                
                logger.info(f"Running {lang} analyzer on {len(lang_files)} files")
                evidence_obj = await analyzer.analyze(
                    changed_files=lang_files,  # Only pass relevant files
                    repo_path=repo_path,
                    pr_context=pr_context
                )
                evidence_list.append(evidence_obj)
            
            # Merge all evidence from all analyzers
            if not evidence_list:
                # No analyzers produced evidence (shouldn't happen, but defensive)
                aq = AnalysisQuality(
                    level=AnalysisLevelEnum.INFERRED_ONLY,
                    confidence=0.1,
                    reason="No files matched detected languages",
                )
                return CodeQualityEvidence(
                    repository_id=repo_id,
                    pr_number=pr_context.get("pr_number"),
                    commit_sha=pr_context.get("commit_sha"),
                    primary_language=profile.primary_language,
                    detected_languages=profile.detected_languages,
                    analysis_quality=aq,
                    analysis_duration_ms=(time.monotonic() - start) * 1000,
                )
            
            evidence = EvidenceMerger.merge(evidence_list)
            self._scan_key_files(evidence, changed_files, repo_path)
            if missing_files:
                evidence.tools_skipped.append("selected-source-unavailable")
                evidence.analysis_quality.degrade("source", "selected-source-unavailable")
            logger.info(f"Merged evidence from {len(evidence_list)} analyzers")

            elapsed_ms = (time.monotonic() - start) * 1000
            evidence.analysis_duration_ms = elapsed_ms

            return evidence

        except Exception as e:
            # Return a degraded evidence package rather than propagating the error
            aq = AnalysisQuality(
                level=AnalysisLevelEnum.INFERRED_ONLY,
                confidence=0.1,
                reason=f"Analyzer failed: {str(e)[:200]}",
            )
            return CodeQualityEvidence(
                repository_id=repo_id,
                pr_number=pr_context.get("pr_number"),
                commit_sha=pr_context.get("commit_sha"),
                primary_language="unknown",
                analysis_quality=aq,
                analysis_duration_ms=(time.monotonic() - start) * 1000,
            )
