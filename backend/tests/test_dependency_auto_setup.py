"""Linking a repository starts dependency evidence without a separate review step."""
from unittest.mock import AsyncMock

import pytest

from domain.services import dependency_collection as dc

SHA, REV = "a" * 64, "b" * 40


def _service(monkeypatch, state, workflow_sha=SHA):
    configs = AsyncMock()
    configs.find_one.return_value = state
    monkeypatch.setattr(dc, "col", lambda name: configs)
    service = dc.DependencyCollection(client=object(), writer=object())
    service.preview = AsyncMock(return_value={"workflow_sha256": workflow_sha, "revision": REV})
    service.approve = AsyncMock(return_value={"status": "installation_pr_created"})
    return service


@pytest.mark.asyncio
async def test_first_link_approves_the_default_workflow_and_opens_its_setup_pr(monkeypatch):
    service = _service(monkeypatch, None)
    assert await service.auto_setup("PRJ-1", "ORG1", "TM") == {"status": "installation_pr_created"}
    project, org, actor, request = service.approve.call_args.args
    assert (project, org, actor) == ("PRJ-1", "ORG1", "TM")
    assert request.create_pr and request.workflow_sha256 == SHA and request.revision == REV
    assert request.branches is None and request.retention == 30 and request.existing is None


@pytest.mark.asyncio
async def test_an_existing_policy_is_never_replaced(monkeypatch):
    service = _service(monkeypatch, {"policy": {"identity": "x"}})
    assert await service.auto_setup("PRJ-1", "ORG1", "TM") is None
    service.preview.assert_not_called()
    service.approve.assert_not_called()


@pytest.mark.asyncio
async def test_a_repository_without_supported_manifests_is_left_alone(monkeypatch):
    service = _service(monkeypatch, {"status": "setup_required"}, workflow_sha=None)
    assert await service.auto_setup("PRJ-1", "ORG1", "TM") is None
    service.approve.assert_not_called()
