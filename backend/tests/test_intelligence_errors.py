"""Engine errors must reach clients as HTTP errors, not as 200 responses."""
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from api.routes import intelligence


@pytest.mark.asyncio
async def test_missing_sprint_is_404(monkeypatch):
    monkeypatch.setattr(intelligence.risk_engine, "analyze_sprint", AsyncMock(return_value={"error": "Sprint not found"}))
    with pytest.raises(HTTPException) as caught:
        await intelligence.analyze_sprint("SPR-NONE", data={}, user={})
    assert caught.value.status_code == 404


@pytest.mark.asyncio
async def test_deployment_without_required_data_is_422(monkeypatch):
    monkeypatch.setattr(intelligence.risk_engine, "analyze_deployment", AsyncMock(
        return_value={"error": "ci_data and deployment_data are required for deployment analysis", "risk_score": None}))
    with pytest.raises(HTTPException) as caught:
        await intelligence.analyze_deployment("DEP-1", data={}, user={})
    assert caught.value.status_code == 422
