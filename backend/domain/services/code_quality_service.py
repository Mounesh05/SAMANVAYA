"""
CodeQualityService — Multi-language code analysis orchestrator.

Uses the NEW intelligence/analyzers/* plugin-based system for comprehensive
code quality analysis across multiple programming languages.
"""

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
    """Use one unambiguous verified Actions report measuring every selected path."""
    import re
    from core.config import settings
    from core.database import col

    project, org, revision = (context.get(key) for key in ("project_id", "organization_id", "commit_sha"))
    repository = context["source_provenance"]["repository"]
    if not org or "coverage" not in evidence.tools_skipped or not paths or not settings.RELEASE_TRUSTED_WORKFLOW_SHA256:
        return
    rows = await col("test_runs").find(
        {"project_id": project, "organization_id": org, "repository": repository, "commit_sha": revision,
         "source": "github_actions", "quality_coverage_files": {"$exists": True}},
        {"_id": 0, "reported_coverage": 1, "quality_coverage_files": 1},
    ).limit(51).to_list(51)
    if len(rows) > 50:
        return
    candidates = {}
    for row in rows:
        report = row.get("reported_coverage") or {}
        provenance = report.get("artifact_provenance") or {}
        if (provenance.get("repository") != repository or provenance.get("commit_sha") != revision
                or provenance.get("verification_scope") != "GITHUB_ARTIFACT_BYTES_AT_RUN"
                or provenance.get("workflow_conclusion") != "success"
                or provenance.get("trusted_workflow") != {
                    "path": settings.RELEASE_TRUSTED_WORKFLOW_PATH, "sha256": settings.RELEASE_TRUSTED_WORKFLOW_SHA256,
                    "branch": settings.RELEASE_TRUSTED_BUILD_REF,
                }
                or not re.fullmatch(r"[a-f0-9]{64}", str(provenance.get("artifact_sha256")))
                or not re.fullmatch(r"[a-f0-9]{64}", str(report.get("report_sha256")))):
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
        evidence.tools_skipped.remove("coverage")
        evidence.tools_executed.append("coverage:github-actions")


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
