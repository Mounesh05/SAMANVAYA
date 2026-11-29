"""
CodeQualityService — Multi-language code analysis orchestrator.

Uses the NEW intelligence/analyzers/* plugin-based system for comprehensive
code quality analysis across multiple programming languages.
"""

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


async def attach_imported_coverage(evidence, paths, context):
    """Use exact-scope measurements from the configured Actions workflow."""
    from core.config import settings
    from core.database import col
    from intelligence.algorithms.discovery.service import QUALITY_CONTEXT_MANIFESTS
    from repositories.pr_repository import PRRepository

    project, org, revision = (context.get(key) for key in ("project_id", "organization_id", "commit_sha"))
    repository = context["source_provenance"]["repository"]
    if not org or not paths or not settings.RELEASE_TRUSTED_WORKFLOW_SHA256:
        return
    scope = {"project_id": project, "organization_id": org, "repository": repository, "commit_sha": revision,
             "source": "github_actions"}
    workflow = {"path": settings.RELEASE_TRUSTED_WORKFLOW_PATH, "sha256": settings.RELEASE_TRUSTED_WORKFLOW_SHA256,
                "branch": settings.RELEASE_TRUSTED_BUILD_REF}
    newer_attempts = {}

    async def verified(report):
        provenance = report.get("artifact_provenance") or {}
        run, attempt = provenance.get("workflow_run_id"), provenance.get("run_attempt")
        repository_id = provenance.get("repository_id")
        if not (provenance.get("repository") == repository and provenance.get("commit_sha") == revision
                and provenance.get("verification_scope") == "GITHUB_ARTIFACT_BYTES_AT_RUN"
                and provenance.get("trusted_workflow") == workflow
                and re.fullmatch(r"[a-f0-9]{64}", str(provenance.get("artifact_sha256")))
                and re.fullmatch(r"[a-f0-9]{64}", str(report.get("report_sha256")))
                and all(type(v) is int and v > 0 for v in (repository_id, run, attempt))):
            return False
        key = (repository_id, run, attempt)
        if key not in newer_attempts:
            newer_attempts[key] = await col("webhook_events").find_one({
                **PRRepository._project_scope([project], org),
                "source": "github", "event_type": "workflow_run", "payload.repository.id": repository_id,
                "payload.workflow_run.head_sha": revision, "payload.workflow_run.id": run,
                "payload.workflow_run.run_attempt": {"$gt": attempt},
            }, {"_id": 1}) is not None
        return not newer_attempts[key]

    required = {name.strip() for name in settings.RELEASE_REQUIRED_TEST_SUITES.split(",") if name.strip()}
    if 0 < len(required) <= 20:
        await attach_imported_test_counts(evidence, col("test_runs"), scope, required, verified)
    if "dependency-advisories-offline" in evidence.tools_skipped and not context.get("source_diagnostics"):
        manifests = {path: digest for path, digest in context["source_provenance"].get("source_hashes", {}).items()
                     if path.rsplit("/", 1)[-1] in QUALITY_CONTEXT_MANIFESTS - {"tsconfig.json"}}
        if manifests:
            await attach_imported_advisories(evidence, col("test_runs"), scope, manifests, verified)
    if "coverage" not in evidence.tools_skipped:
        return
    rows = await col("test_runs").find(
        {**scope, "quality_coverage_files": {"$exists": True}},
        {"_id": 0, "reported_coverage": 1, "quality_coverage_files": 1},
    ).limit(51).to_list(51)
    if len(rows) > 50:
        return
    candidates = {}
    for row in rows:
        report = row.get("reported_coverage") or {}
        provenance = report.get("artifact_provenance") or {}
        if not await verified(report) or provenance.get("workflow_conclusion") != "success":
            continue
        files = {entry["path"]: (entry["covered"], entry["statements"]) for entry in row["quality_coverage_files"]}
        if not files.keys() >= set(paths):
            continue
        covered, total = map(sum, zip(*(files[path] for path in paths)))
        if total > 0:
            key = (provenance["artifact_sha256"], report["report_sha256"])
            candidates[key] = (covered, total, {
                **provenance, "report_sha256": report["report_sha256"], "report_path": report["report_path"],
                "scope": "selected_files", "paths": paths,
            })
    if len(candidates) == 1:
        covered, total, provenance = next(iter(candidates.values()))
        evidence.testing.coverage_percentage = 100 * covered / total
        evidence.testing.coverage_status = "reported"
        evidence.testing.coverage_unavailable_reason = None
        evidence.testing.coverage_provenance = {**provenance, "covered_lines": covered, "statement_lines": total}
        evidence.supply_metric("coverage")
        evidence.tools_executed.append("coverage:github-actions")


async def attach_imported_test_counts(evidence, collection, scope, required, verified):
    # Match logical names to the existing trusted workflow's attempt-suffixed artifact names.
    rows = await collection.find({**scope, "artifact_provenance.trusted_workflow": {"$exists": True}},
                                 {"_id": 0, "reported_coverage": 0, "quality_coverage_files": 0,
                                  "quality_dependency_report": 0}).limit(51).to_list(51)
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
                or not artifact_name.endswith(suffix) or report_path != row.get("report_path")):
            continue
        suite = artifact_name.removesuffix(suffix) + "/" + report_path
        if suite in required:
            attempts.setdefault((run, attempt), []).append((suite, row))
    if not attempts:
        return
    run, attempt = max(attempts)
    current = attempts[(run, attempt)]
    if len(current) != len(required) or {suite for suite, _ in current} != required:
        return
    if len({row["report_sha256"] for _, row in current}) != len(current):
        return
    counts = [tuple(row.get(key) for key in count_fields) for _, row in current]
    if any(any(type(value) is not int or value < 0 for value in count)
           or not 0 < count[0] == sum(count[1:]) for count in counts):
        return
    testing = evidence.testing
    testing.total_tests, testing.passed_tests, testing.failed_tests, testing.skipped_tests = map(sum, zip(*counts))
    testing.test_count_provenance = {**scope, "scope": "required_published_ci_suites",
        "workflow_run_id": run, "run_attempt": attempt,
        "reports": [{"suite": suite, "report_sha256": row["report_sha256"],
                     "artifact_sha256": row["artifact_provenance"]["artifact_sha256"]} for suite, row in sorted(current)]}
    evidence.tools_executed.append("junit:github-actions")
    evidence.supply_metric("pytest")


async def attach_imported_advisories(evidence, collection, scope, manifests, verified):
    rows = await collection.find({**scope, "quality_dependency_report": {"$exists": True}},
                                 {"_id": 0, "quality_dependency_report": 1}).limit(51).to_list(51)
    if len(rows) > 50:
        return
    reports = {}
    for row in rows:
        report = row["quality_dependency_report"]
        if report.get("manifests") == manifests and await verified(report):
            p = report["artifact_provenance"]
            if p.get("workflow_conclusion") == "success":
                reports[(p["artifact_sha256"], report["report_sha256"])] = report
    if len(reports) != 1:
        return
    report = next(iter(reports.values()))
    evidence.security.dependency_vulnerabilities = report["findings"]
    evidence.security.dependency_advisory_provenance = {
        **report["artifact_provenance"], "report_sha256": report["report_sha256"],
        "report_path": report["report_path"], "manifests": manifests,
    }
    evidence.supply_metric("dependency-advisories-offline")
    evidence.tools_executed.append("dependency-advisories:github-actions")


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
                        await attach_imported_coverage(isolated, selected, pr_context)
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
