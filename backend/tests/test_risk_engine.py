"""
Tests for the Risk Engine.
"""

from datetime import date

import pytest
from integrations.github.normalizer import GitHubNormalizer
from intelligence import sprint_risk
from intelligence.pr_risk import assess, sensitive_areas
from intelligence.quality_engine import QualityEngine
from intelligence.risk_engine import RiskEngine
from intelligence.rules.risk_rules import RiskRules


class TestRiskClassification:
    """Test risk level classification."""

    def test_classify_critical(self):
        assert RiskRules.classify_risk_level(70) == "CRITICAL"
        assert RiskRules.classify_risk_level(100) == "CRITICAL"

    def test_classify_high(self):
        assert RiskRules.classify_risk_level(50) == "HIGH"
        assert RiskRules.classify_risk_level(69) == "HIGH"

    def test_classify_medium(self):
        assert RiskRules.classify_risk_level(30) == "MEDIUM"
        assert RiskRules.classify_risk_level(49) == "MEDIUM"

    def test_classify_low(self):
        assert RiskRules.classify_risk_level(0) == "LOW"
        assert RiskRules.classify_risk_level(29) == "LOW"


class TestAggregateRiskScores:
    """Test risk score aggregation."""

    def test_equal_weights(self):
        scores = [80, 40, 60]
        result = RiskRules.aggregate_risk_scores(scores)
        assert result == 60

    def test_custom_weights(self):
        scores = [80, 40]
        weights = [0.7, 0.3]
        result = RiskRules.aggregate_risk_scores(scores, weights)
        # 80*0.7 + 40*0.3 = 56 + 12 = 68
        assert result == 68

    def test_empty_scores(self):
        assert RiskRules.aggregate_risk_scores([]) == 0

    def test_single_score(self):
        assert RiskRules.aggregate_risk_scores([75]) == 75

    def test_mismatched_lengths_raises(self):
        with pytest.raises(ValueError, match="same length"):
            RiskRules.aggregate_risk_scores([1, 2], [1.0])


class TestDetermineActionRequired:
    """Test action determination based on risk level."""

    def test_critical_pr_actions(self):
        result = RiskRules.determine_action_required("CRITICAL", "pull_request")
        assert result["urgency"] == "immediate"
        assert result["requires_approval"] is True
        assert len(result["actions"]) > 0

    def test_low_sprint_actions(self):
        result = RiskRules.determine_action_required("LOW", "sprint")
        assert result["urgency"] == "normal"
        assert result["requires_approval"] is False

    def test_unknown_entity_type(self):
        result = RiskRules.determine_action_required("HIGH", "unknown_type")
        assert result["actions"] == []


class TestPRRisk:
    """Review priority comes from the likelihood x impact matrix; CI is a separate gate."""

    @pytest.mark.parametrize("files,lines,paths,level", [
        (2, 400, ["src/app.py"], "LOW"),
        (2, 401, ["src/app.py"], "MEDIUM"),
        (10, 50, ["src/app.py"], "LOW"),
        (11, 50, ["src/app.py"], "MEDIUM"),
        (2, 1000, ["src/app.py"], "MEDIUM"),
        (2, 1001, ["src/app.py"], "HIGH"),
        (49, 50, ["src/app.py"], "MEDIUM"),
        (50, 50, ["src/app.py"], "HIGH"),
        (1, 5, ["api/auth/login.py"], "MEDIUM"),
        (12, 640, ["backend/migrations/seed.py"], "HIGH"),
        (2, 1001, ["src/loginForm.jsx"], "CRITICAL"),
        (1, 5, [".github/workflows/ci.yml"], "MEDIUM"),
        (2, 401, ["README.md", "src/auth.test.js"], "LOW"),
        (2, 1001, ["README.md"], "MEDIUM"),
        (12, 640, ["src/app.py"], "MEDIUM"),
    ])
    def test_matrix(self, files, lines, paths, level):
        assert assess(files, lines, paths)["risk_level"] == level

    def test_sensitive_words_match_whole_words_only(self):
        assert sensitive_areas(["src/author.py", "src/pages/workflows/Board.jsx", "tests/test_auth.py"]) == []

    @pytest.mark.parametrize("ci,gate", [
        ("failing", "blocked"), ("pending", "waiting"), ("passing", "passed"), ("unknown", "unverified"), (None, "unverified"),
    ])
    def test_ci_sets_the_gate_and_never_the_priority(self, ci, gate):
        result = assess(2, 20, ["src/app.py"], ci)
        assert (result["merge_gate"], result["risk_level"]) == (gate, "LOW")
        assert ("CI result" in result["missing_evidence"]) == (gate in ("waiting", "unverified"))

    def test_partial_or_absent_file_data_is_reported_not_treated_as_low(self):
        partial = assess(100, 10, ["README.md"], files_truncated=True)
        assert partial["risk_level"] == "HIGH" and "Complete changed-file list" in partial["missing_evidence"]
        absent = assess(None, None, [])
        assert absent["risk_level"] == "MEDIUM" and "Change size" in absent["missing_evidence"]

    def test_engine_maps_test_counts_to_the_gate(self):
        import asyncio
        result = asyncio.run(RiskEngine().analyze_pull_request(
            "PR-1", files_changed=1, lines_added=5, lines_deleted=0, changed_files=["a.py"], tests_passed=9, tests_failed=1))
        assert result["merge_gate"] == "blocked" and result["risk_score"] is None

    def test_generated_and_deleted_files_do_not_inflate_review_size(self):
        stats = GitHubNormalizer.normalize_pr_files([
            {"filename": "package-lock.json", "additions": 9000, "deletions": 10, "status": "modified"},
            {"filename": "old.py", "additions": 0, "deletions": 800, "status": "removed"},
            {"filename": "app.py", "additions": 5, "deletions": 2, "status": "modified"},
        ])
        assert (stats["review_files"], stats["review_lines_added"], stats["review_lines_deleted"]) == (2, 5, 3)
        assert stats["files_changed"] == 3 and stats["lines_added"] == 9005


class TestSprintRisk:
    """Sprint risk is the earned-value schedule index, raised one level by blocked work."""

    @pytest.mark.parametrize("done,blocked,elapsed,spi,level", [
        (10, 0, 0.5, 1.0, "LOW"),
        (9, 0, 0.5, 0.9, "MEDIUM"),
        (8, 0, 0.5, 0.8, "MEDIUM"),
        (7, 0, 0.5, 0.7, "HIGH"),
        (10, 1, 0.5, 1.0, "MEDIUM"),
        (5, 2, 0.5, 0.5, "CRITICAL"),
        (0, 0, None, None, "LOW"),
    ])
    def test_levels(self, done, blocked, elapsed, spi, level):
        result = sprint_risk.assess(done, 20, blocked, elapsed)
        assert (result["schedule_performance_index"], result["risk_level"]) == (spi, level)
        assert bool(result["missing_evidence"]) == (spi is None)

    @pytest.mark.parametrize("today,status,share", [
        (date(2026, 12, 1), "active", None),  # first day: nothing can be late yet
        (date(2026, 12, 6), "active", 0.5),
        (date(2026, 12, 10), "active", 0.9),  # the last day is not over
        (date(2026, 12, 20), "active", 1.0),
        (date(2026, 12, 6), "planning", None),
        (date(2026, 12, 6), "completed", 1.0),
    ])
    def test_elapsed_share(self, today, status, share):
        assert sprint_risk.elapsed_share("2026-12-01", "2026-12-10T00:00:00Z", status, today) == share

    def test_empty_sprint_has_no_index(self):
        assert sprint_risk.assess(0, 0, 0, 0.5)["schedule_performance_index"] is None


class TestDeploymentRisk:
    @pytest.mark.parametrize("failed,rollbacks,level", [(10, 4, "LOW"), (11, 0, "MEDIUM"), (15, 0, "MEDIUM"), (3, 16, "HIGH")])
    def test_change_fail_rate(self, failed, rollbacks, level):
        import asyncio
        result = asyncio.run(RiskEngine().analyze_deployment(
            "D-1", {"builds_total": 0, "builds_passed": 0, "builds_failed": 0},
            {"deployments_total": 100, "deployments_successful": 100 - failed, "deployments_failed": failed, "rollbacks": rollbacks}))
        assert result["risk_level"] == level and result["metrics"]["change_fail_rate"] == max(failed, rollbacks)


class TestQualityGate:
    def _gate(self, **changes):
        from intelligence.evidence.models import CodeQualityEvidence
        evidence = CodeQualityEvidence(repository_id="P", primary_language="python", files_analyzed=1,
                                       tools_executed=["ruff"], detected_languages=["python"])
        evidence.testing.coverage_percentage = changes.get("coverage", 80.0)
        evidence.duplication.duplication_percentage = changes.get("duplication", 3.0)
        evidence.security.high_count = changes.get("high", 0)
        evidence.security.dependency_advisory_provenance = {"scope": changes.get("scope", "complete")}
        evidence.security.dependency_vulnerabilities = [{"severity": s} for s in changes.get("vulnerable", [])]
        return QualityEngine().gate(evidence)["status"]

    @pytest.mark.parametrize("changes,status", [
        ({}, "passed"),
        ({"coverage": 79.9}, "failed"),
        ({"duplication": 3.1}, "failed"),
        ({"high": 1}, "failed"),
        ({"coverage": None}, "not_verified"),
        ({"coverage": None, "high": 1}, "failed"),
        ({"scope": "partial"}, "not_verified"),
        ({"scope": "partial", "vulnerable": ["high"]}, "failed"),
        ({"vulnerable": ["low"]}, "passed"),
    ])
    def test_status(self, changes, status):
        assert self._gate(**changes) == status
