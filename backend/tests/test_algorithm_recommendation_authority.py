"""Regression controls for revoked algorithm recommendations at publication and read time."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from domain.services.pr_algorithm_intelligence_service import PRAlgorithmIntelligenceService
from repositories import recommendation_repository as module


@pytest.mark.asyncio
async def test_revoked_authority_after_insert_marks_recommendation_historical():
    recommendations = SimpleNamespace(update_one=AsyncMock())
    prs = SimpleNamespace(find_one=AsyncMock(return_value={"id": "PR1"}))
    collections = {"recommendations": recommendations, "pull_requests": prs}
    service = SimpleNamespace(collection=collections.__getitem__, fresh=AsyncMock(return_value=False))
    doc = {"run_id": "analysis", "pr_id": "PR1", "project_id": "P1", "head_sha": "head"}
    row = {"current": {"function_id": "fn", "qualified_name": "solve"}}
    rec_id, _ = await PRAlgorithmIntelligenceService.publish_recommendation(service, doc, row, {"run_id": "benchmark"})
    assert recommendations.update_one.await_count == 2
    assert recommendations.update_one.await_args.args == ({"id": rec_id}, {"$set": {"status": "obsolete", "historical_only": True}})


@pytest.mark.asyncio
async def test_read_revoked_authority_is_historical_before_recommendation_update(monkeypatch):
    recommendations = SimpleNamespace(update_one=AsyncMock())
    collections = {
        "recommendations": recommendations,
        "pull_requests": SimpleNamespace(find_one=AsyncMock(return_value={"head_sha": "head", "algorithm_intelligence_run_id": "analysis", "status": "open"})),
        "code_quality_runs": SimpleNamespace(find_one=AsyncMock(return_value={"status": "completed", "authority_review_required": True})),
        "algorithm_benchmark_runs": SimpleNamespace(find_one=AsyncMock(return_value={"decision": {}})),
    }
    monkeypatch.setattr(module, "db", collections)
    repo = module.RecommendationRepository()
    record = {"id": "REC1", "entity_id": "PR1", "project_id": "P1", "algorithm_analysis_run_id": "analysis", "benchmark_run_id": "benchmark", "head_sha": "head", "status": "pending"}
    assert await repo._current_algorithm_records([record], "pending") == []
    assert record["historical_only"] is True
    recommendations.update_one.assert_awaited_once()


@pytest.mark.asyncio
async def test_action_write_cannot_resurrect_concurrently_invalidated_recommendation(monkeypatch):
    async def update(query, change):
        # The record became historical after the read, before this write.
        guarded = query.get("historical_only") == {"$ne": True}
        return SimpleNamespace(modified_count=0 if guarded else 1)
    recommendations = SimpleNamespace(update_one=AsyncMock(side_effect=update))
    monkeypatch.setattr(module, "db", {"recommendations": recommendations})
    repo = module.RecommendationRepository()
    repo.find_by_id = AsyncMock(return_value={"id": "REC1", "algorithm_analysis_run_id": "analysis", "status": "pending"})
    assert not await repo.update_status("REC1", "accepted", "reviewer")
