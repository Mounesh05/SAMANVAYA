"""Dependency evidence configuration and reconciliation for a connected project."""

from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from core.authorization import verify_project_access
from core.config import settings
from core.dependencies import get_current_user, require_permission
from core.permissions import Permission
from domain.services.dependency_collection import DependencyCollection

router = APIRouter(prefix="/projects/{project_id}/dependency-evidence")
BranchName = Annotated[str, Field(min_length=1, max_length=120)]


class EvidenceSettings(BaseModel):
    branches: list[BranchName] | None = Field(default=None, min_length=1, max_length=10)
    schedule: str = Field(default="", max_length=48)
    retention: int = Field(default=30, ge=1, le=90)
    existing: str | None = Field(default=None, max_length=160)


class EvidenceApproval(EvidenceSettings):
    workflow_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    create_pr: bool = False
    manual_pr: int | None = Field(default=None, gt=0, lt=2**31)


async def operation(project, user, action, *, github=True):
    await verify_project_access(user, project)
    org = user.get("org_id")
    if not isinstance(org, str) or not org:
        raise HTTPException(403, "An organization is required for dependency evidence")
    if github and not settings.GITHUB_TOKEN:
        raise HTTPException(503, "The GitHub read integration must be configured")
    try:
        return await action(DependencyCollection(), org)
    except httpx.HTTPError as error:
        from integrations.github.ci_evidence import failure_details

        details = failure_details(error)
        if details["kind"] == "rate_limited":
            raise HTTPException(429, "GitHub is rate limited. Retry later.") from None
        raise HTTPException(503, "GitHub evidence is temporarily unavailable. Check repository and Actions access.") from None
    except ValueError as error:
        # Parser and provider exceptions may embed customer-controlled inputs.
        message = error.args[0] if type(error) is ValueError and len(error.args) == 1 else None
        if isinstance(message, str) and message.startswith(("Use five cron", "Select one to ten", "Scheduled audits",
                                                           "The selected workflow", "The workflow path is already occupied")):
            raise HTTPException(422, message) from None
        raise HTTPException(409, "GitHub evidence discovery or setup did not pass validation") from None


@router.get("")
async def status(project_id: str, user: dict = Depends(get_current_user)):
    return await operation(project_id, user, lambda svc, org: svc.status(project_id, org), github=False)


@router.post("/preview")
async def preview(project_id: str, body: EvidenceSettings, user: dict = Depends(get_current_user)):
    return await operation(project_id, user, lambda svc, org: svc.preview(
        project_id, org, body.branches, body.schedule, body.retention, body.existing,
    ))


@router.post("/approve")
async def approve(project_id: str, body: EvidenceApproval,
                  user: dict = Depends(require_permission(Permission.MANAGE_TEST_AUTOMATION))):
    return await operation(project_id, user, lambda svc, org: svc.approve(
        project_id, org, user["employee_id"], body,
    ))


@router.post("/sync")
async def synchronize(project_id: str, user: dict = Depends(require_permission(Permission.MANAGE_TEST_AUTOMATION))):
    return await operation(project_id, user, lambda svc, org: svc.reconcile(project_id, org))
