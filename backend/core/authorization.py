"""
Resource-level authorization helpers.

These functions verify that the current user has access to specific resources
(projects, tasks, stories, teams) based on their role and assignments.

Authorization hierarchy (highest to lowest access):
- CEO: Access all resources (in their organisation when one is set)
- PM: Access the projects they manage (CR-013: users.project_ids)
- LEAD: Access all resources for their team
- DEVELOPER/QA/DEVOPS: Access only assigned projects and their resources
"""

from fastapi import HTTPException
from core.permissions import Permission, get_user_permissions
from repositories.task_repository import TaskRepository
from repositories.project_repository import ProjectRepository
from repositories.story_repository import StoryRepository


# Repository instances
_task_repo = TaskRepository()
_project_repo = ProjectRepository()
_story_repo = StoryRepository()


def has_global_access(user: dict) -> bool:
    """
    Check if user has global access (CEO role).

    CEO can access all resources across all organizations and projects.

    Args:
        user: Current user from JWT token

    Returns:
        True if user is CEO
    """
    role = user.get("role", user.get("organizational_role", "")).upper()
    return role == "CEO"


def has_org_access(user: dict) -> bool:
    """
    Check if user has organization-wide access.

    CR-013: only the CEO. PMs are limited to the projects they manage
    (``managed_project_ids``); organisation-wide views are executive only.
    """
    role = user.get("role", user.get("organizational_role", "")).upper()
    return role == "CEO"


def _role(user: dict) -> str:
    return (user.get("role", user.get("organizational_role", "")) or "").upper()


def managed_project_ids(user: dict) -> set:
    """CR-013: projects a PM manages (their assigned projects)."""
    return set(user.get("project_ids") or [])


def _other_org(user: dict, project: dict) -> bool:
    """Explicit, conflicting organization labels never grant project access."""
    own = user.get("org_id")
    if user.get("organization_id", own) != own:
        return True
    if own is None:
        return False
    return any(field in project and project[field] != own for field in ("org_id", "organization_id"))


async def project_member_ids(project_ids) -> set:
    """Employees assigned to, or on a team that owns, any of these projects."""
    from core.database import col
    project_ids = list(project_ids)
    if not project_ids:
        return set()
    projects = await _project_repo.find_all({"id": {"$in": project_ids}})
    team_ids = [p.get("team_id") for p in projects if p.get("team_id")]
    query = {"$or": [{"project_ids": {"$in": project_ids}}] + ([{"team_id": {"$in": team_ids}}] if team_ids else [])}
    people = await col("users").find(query, {"_id": 0, "employee_id": 1}).to_list(length=None)
    return {p["employee_id"] for p in people if p.get("employee_id")}


def has_team_access(user: dict, team_id: str) -> bool:
    """
    Check if user has access to a specific team.

    Access rules:
    - CEO/HR/admin: Access all teams (CR-013: PM teams are checked in
      verify_team_access against the PM's projects)
    - Others: Access only their own team

    Args:
        user: Current user from JWT token
        team_id: Team ID to check access for

    Returns:
        True if user can access the team
    """
    role = user.get("role", user.get("organizational_role", "")).upper()
    if has_org_access(user) or role == "HR" or user.get("is_admin", False):
        return True

    user_team_id = user.get("team_id")
    return user_team_id == team_id


async def verify_project_access(
    user: dict,
    project_id: str,
    *,
    require_write: bool = False
) -> None:
    """
    Verify user has access to a project.

    Access rules:
    - CEO: Access all projects (read and write)
    - PM: Access only the projects they manage (read and write)
    - LEAD: Access all projects for their team (read and write)
    - Others: Read their team's projects and those in user['project_ids']

    Args:
        user: Current user from JWT token
        project_id: Project ID to check access for
        require_write: If True, blocks non-LEAD developers from write operations.
                      CEO/PM/LEAD roles have implicit write access to their scope.
                      Note: The authorization model does not track granular write
                      permissions; this flag enforces the baseline policy that only
                      LEADs and above can modify projects.

    Raises:
        HTTPException 404: If project not found
        HTTPException 403: If user lacks access to this project
    """
    # CEO has global access (CR-013: within their organisation when set)
    if has_global_access(user):
        if user.get("org_id"):
            project = await _project_repo.find_by_id(project_id)
            if project and _other_org(user, project):
                raise HTTPException(status_code=403, detail="This project belongs to another organisation")
        return

    # Fetch project to check ownership
    project = await _project_repo.find_by_id(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # CR-013: never across organisations.
    if _other_org(user, project):
        raise HTTPException(status_code=403, detail="This project belongs to another organisation")

    # CR-013: a PM reads and manages only the projects they manage.
    if _role(user) == "PM":
        if project_id in managed_project_ids(user):
            return
        raise HTTPException(status_code=403, detail="You don't manage this project")

    # LEAD can access all projects for their team
    role = user.get("role", user.get("organizational_role", "")).upper()
    if role == "LEAD":
        user_team_id = user.get("team_id")
        project_team_id = project.get("team_id")
        if user_team_id and project_team_id == user_team_id:
            if require_write:
                # LEADs have write access to their team's projects
                return
            return

    # Team members can read projects assigned to their team. This keeps
    # project visibility aligned with the team membership used elsewhere.
    if (
        not require_write
        and user.get("team_id")
        and project.get("team_id") == user.get("team_id")
    ):
        return

    # Others: check if project is in their assigned projects
    user_project_ids = user.get("project_ids", [])
    if project_id in user_project_ids:
        if require_write:
            # LEAD role has write access to assigned projects
            # Non-lead roles don't have write access
            if role != "LEAD":
                raise HTTPException(
                    status_code=403,
                    detail="You don't have write access to this project"
                )
        return

    # Access denied
    raise HTTPException(
        status_code=403,
        detail="You don't have access to this project"
    )


async def verify_work_item_creation(user: dict, project_id: str, assignee_id: str | None) -> bool:
    """
    Authorize creating a task or story in a project.

    Returns True for project managers (write access to the project), who may
    assign the item to anyone. Contributors (read access to an assigned or team
    project, e.g. DEVELOPER) may create items only for themselves; the caller
    decides what a contributor-created item looks like (e.g. a draft story).

    Raises:
        HTTPException 403: outside the project, or assigning to someone else
        HTTPException 404: project not found
    """
    try:
        await verify_project_access(user, project_id, require_write=True)
        return True
    except HTTPException as error:
        if error.status_code != 403:
            raise
    # Contributor path: read access is required (assigned or team project).
    await verify_project_access(user, project_id)
    if assignee_id != user.get("employee_id"):
        raise HTTPException(
            status_code=403,
            detail="You can only create work items assigned to yourself",
        )
    return False


async def verify_task_access(
    user: dict,
    task_id: str,
    *,
    require_write: bool = False
) -> str:
    """
    Verify user has access to a task (via its project).

    Tasks are accessed through their parent project. User must have access
    to the project that owns the task.

    Args:
        user: Current user from JWT token
        task_id: Task ID to check access for
        require_write: If True, checks write permissions (currently same as read)

    Returns:
        The task's project_id (for convenience, avoids re-fetching)

    Raises:
        HTTPException 404: If task not found
        HTTPException 403: If user lacks access to the task's project
    """
    # Fetch task to get its project
    task = await _task_repo.find_by_id(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    project_id = task.get("project_id")
    if not project_id:
        # Task has no project - should not happen in normal flow
        raise HTTPException(status_code=500, detail="Task has no associated project")

    # Verify access to the task's project
    await verify_project_access(user, project_id, require_write=require_write)

    return project_id


def _permissions(user: dict):
    return get_user_permissions(
        user.get("role", user.get("organizational_role", "")),
        user.get("is_admin", False),
        user.get("designation"),
    )


# CR-002: QA sign-off. Work waiting in Review can be passed (done) or failed
# (back to in_progress) by SIGN_OFF_WORK holders in their projects.
SIGN_OFF_FROM = "review"
SIGN_OFF_TO = frozenset({"done", "in_progress", "changes_requested"})


def _is_sign_off(user: dict, current_status: str | None, new_status: str | None) -> bool:
    return (
        Permission.SIGN_OFF_WORK in _permissions(user)
        and current_status == SIGN_OFF_FROM
        and new_status in SIGN_OFF_TO
    )


async def verify_task_status_update_access(user: dict, task_id: str, new_status: str | None = None) -> str:
    """MOVE_TASK holders (PM, Lead) move any task they can write to;
    TRANSITION_TASK holders move their own tasks, or sign off Review work (QA).
    Nobody completes their own task, whatever their role."""
    permissions = _permissions(user)
    task = await _task_repo.find_by_id(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    employee_id = user.get("employee_id", user.get("id"))
    own = task.get("assignee_id") == employee_id
    # Four-eyes: completing work needs someone else: QA sign-off or another MOVE_TASK holder (Lead/PM).
    if new_status == "done" and own:
        raise HTTPException(status_code=403, detail="Completing your own task needs sign-off from QA or another Lead or PM")
    if Permission.MOVE_TASK in permissions:
        return await verify_task_access(user, task_id, require_write=True)
    if Permission.TRANSITION_TASK in permissions:
        if new_status == "done" and not _is_sign_off(user, task.get("status"), new_status):
            raise HTTPException(status_code=403, detail="Completing a task needs sign-off from QA or your Lead")
        if not own and not _is_sign_off(user, task.get("status"), new_status):
            raise HTTPException(
                status_code=403,
                detail="You can only update tasks assigned to you",
            )
        return await verify_task_access(user, task_id)
    raise HTTPException(status_code=403, detail="Insufficient task update permissions")


async def verify_story_access(
    user: dict,
    story_id: str,
    *,
    require_write: bool = False
) -> str:
    """
    Verify user has access to a story (via its project).

    Stories are accessed through their parent project. User must have access
    to the project that owns the story.

    Args:
        user: Current user from JWT token
        story_id: Story ID to check access for
        require_write: If True, checks write permissions (currently same as read)

    Returns:
        The story's project_id (for convenience, avoids re-fetching)

    Raises:
        HTTPException 404: If story not found
        HTTPException 403: If user lacks access to the story's project
    """
    # Fetch story to get its project
    story = await _story_repo.find_by_id(story_id)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found")

    project_id = story.get("project_id")
    if not project_id:
        # Story has no project - should not happen in normal flow
        raise HTTPException(status_code=500, detail="Story has no associated project")

    # Verify access to the story's project
    await verify_project_access(user, project_id, require_write=require_write)

    return project_id


async def verify_story_status_update_access(user: dict, story_id: str, new_status: str) -> dict:
    """
    Authorize changing a story's status (Stories page and board drag-and-drop).

    - A DRAFT story can only be accepted into "todo", and only by a backlog
      owner: ACCEPT_STORY permission plus write access to the project.
    - Developers can move only stories assigned to them.
    - Nobody completes their own story, whatever their role.
    - Everyone else keeps project-level access, as before.

    Returns the story document.
    """
    project_id = await verify_story_access(user, story_id)
    story = await _story_repo.find_by_id(story_id)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found")

    if story.get("status") == "draft":
        if Permission.ACCEPT_STORY not in _permissions(user):
            raise HTTPException(status_code=403, detail="Only a Lead or PM can accept a draft story")
        await verify_project_access(user, project_id, require_write=True)
        if new_status != "todo":
            raise HTTPException(status_code=409, detail="A draft story must be accepted into todo first")
    elif new_status == "done" and story.get("assignee_id") == user.get("employee_id", user.get("id")):
        raise HTTPException(status_code=403, detail="Completing your own story needs sign-off from QA or another Lead or PM")
    elif (
        # CR-001 (Developer) and CR-003 (DevOps): own stories only.
        (user.get("role") or user.get("organizational_role") or "").upper() in {"DEVELOPER", "DEVOPS"}
        and story.get("assignee_id") != user.get("employee_id")
    ):
        raise HTTPException(status_code=403, detail="You can only update stories assigned to you")
    elif (
        # CR-002: sign-off holders who don't own the backlog (QA) may only pass
        # or fail stories waiting in Review, unless the story is theirs.
        Permission.SIGN_OFF_WORK in _permissions(user)
        and Permission.ACCEPT_STORY not in _permissions(user)
        and story.get("assignee_id") != user.get("employee_id")
        and not _is_sign_off(user, story.get("status"), new_status)
    ):
        raise HTTPException(
            status_code=403,
            detail="QA can only pass (Review -> Done) or fail (Review -> In Progress) a story",
        )
    return story


async def verify_team_access(user: dict, team_id: str) -> None:
    """
    Verify user has access to team data.

    Access rules:
    - CEO: Access all teams
    - PM: Access all teams in their org
    - LEAD: Access their own team
    - Others: Access their own team only

    Args:
        user: Current user from JWT token
        team_id: Team ID to check access for

    Raises:
        HTTPException 403: If user lacks access to this team

    Note: Currently does not verify team exists (no TeamRepository).
          In production, should verify team exists first.
    """
    # Tenant boundary first: a team of another organisation does not exist for this caller.
    if not await team_in_organization(user, team_id):
        raise HTTPException(status_code=404, detail="Team not found")

    # CR-013: a PM can open the teams that own the projects they manage.
    if _role(user) == "PM" and managed_project_ids(user):
        owned = await _project_repo.find_all({"id": {"$in": sorted(managed_project_ids(user))}, "team_id": team_id})
        if owned:
            return

    # Check access
    if not has_team_access(user, team_id):
        raise HTTPException(
            status_code=403,
            detail="You don't have access to this team"
        )


def user_organization(user: dict) -> str | None:
    organization = user.get("org_id")
    return organization if isinstance(organization, str) and organization.strip() else None


def team_organization_filter(user: dict) -> dict:
    """Teams of the caller's organisation; matches nothing when the caller has no tenant."""
    organization = user_organization(user)
    return same_organization_filter(organization) if organization else {"_id": {"$exists": False}}


async def team_in_organization(user: dict, team_id: str) -> bool:
    from core.database import col
    return bool(await col("teams").find_one({"team_id": team_id, **team_organization_filter(user)}, {"_id": 1}))


async def own_work_scope(user: dict, assignee_id: str) -> dict:
    """Your own work list stops at projects you can still open; an old assignment grants nothing.

    Managers reading someone else's list are not narrowed, so work left by a
    person who moved or was deactivated can still be found and reassigned.
    """
    if assignee_id != user.get("employee_id") or has_org_access(user):
        return {}
    from repositories.pr_repository import PRRepository
    return await PRRepository().member_scope(user)


async def verify_can_view_user_tasks(user: dict, target_user_id: str) -> None:
    """
    Verify if current user can view another user's tasks.

    Access rules:
    - Users can always view their own tasks
    - CEO and PM can view anyone's tasks
    - Others cannot view other users' tasks

    Args:
        user: Current user from JWT token
        target_user_id: Employee ID whose tasks are being accessed

    Raises:
        HTTPException 403: If user cannot view target user's tasks
    """
    current_user_id = user.get("employee_id", user.get("id", ""))

    # Can always view own tasks
    if target_user_id == current_user_id:
        return

    # CEO can view anyone's tasks in their own organisation
    if has_org_access(user) and target_user_id in await organization_employee_ids(user):
        return

    # CR-013: a PM can view the tasks of people on the projects they manage.
    if _role(user) == "PM" and target_user_id in await project_member_ids(managed_project_ids(user)):
        return

    # CR-005 (Decision 4): Leads can view the tasks of the people they manage.
    role = user.get("role", user.get("organizational_role", "")).upper()
    if role == "LEAD" and target_user_id in await team_member_ids(user):
        return

    # Others cannot view other users' tasks
    raise HTTPException(
        status_code=403,
        detail="You can only view your own tasks"
    )


def same_organization_filter(organization: str) -> dict:
    """Rows in this organisation: org_id equal and no conflicting organization_id alias."""
    return {"org_id": {"$eq": organization, "$not": {"$type": "array"}},
            "$or": [{"organization_id": {"$exists": False}},
                    {"organization_id": {"$eq": organization, "$not": {"$type": "array"}}}]}


async def organization_employee_ids(user: dict) -> set[str]:
    """Employee IDs in the caller's organisation; empty when the caller has no tenant."""
    from core.database import col

    organization = user.get("org_id")
    if not isinstance(organization, str) or not organization.strip():
        return set()
    rows = await col("users").find(same_organization_filter(organization),
                                   {"_id": 0, "employee_id": 1}).to_list(None)
    return {row["employee_id"] for row in rows if isinstance(row.get("employee_id"), str)}


LEAD_MANAGED_ROLES = ("DEVELOPER", "QA", "DEVOPS")


async def team_member_ids(user: dict) -> set[str]:
    """
    CR-004: the people a Lead manages: their team, plus anyone assigned to a
    project the Lead can access. Always includes the Lead themselves.
    """
    from core.database import col  # local import keeps this module's imports light

    own_id = user.get("employee_id", user.get("id", ""))
    organization = user.get("org_id")
    if not isinstance(organization, str) or not organization.strip():
        return {own_id} if own_id else set()  # no tenant: nobody else, fail closed
    clauses = []
    if user.get("team_id"):
        clauses.append({"team_id": user["team_id"]})
    project_ids = await get_accessible_project_ids(user)
    if project_ids:
        clauses.append({"project_ids": {"$in": project_ids}})
    ids = {own_id} if own_id else set()
    if clauses:
        # A Lead manages engineers (developers, QA, DevOps), not PMs, HR or other Leads on shared projects.
        rows = await col("users").find({"$and": [{"$or": clauses}, same_organization_filter(organization),
                                                 {"role": {"$in": list(LEAD_MANAGED_ROLES)}}]},
                                       {"_id": 0, "employee_id": 1}).to_list(5000)
        ids.update(row["employee_id"] for row in rows if row.get("employee_id"))
    return ids


async def verify_can_view_person_evaluations(user: dict, employee_id: str) -> None:
    """
    CR-004: who may read or run AI evaluations about a person.

    - Everyone: their own.
    - CEO: anyone (organisation-wide).
    - Lead: members of their team or of projects they can access.
    - Others: no one else.
    """
    own_id = user.get("employee_id", user.get("id", ""))
    if employee_id == own_id:
        return
    if has_global_access(user):
        # Organisation-wide means the CEO's organisation only (audit EV-01).
        if employee_id in await organization_employee_ids(user):
            return
        raise HTTPException(status_code=403, detail="This employee is not in your organization")
    role = user.get("role", user.get("organizational_role", "")).upper()
    if role == "LEAD" and employee_id in await team_member_ids(user):
        return
    raise HTTPException(status_code=403, detail="You can only see evaluations of your own team")


async def get_accessible_project_ids(user: dict) -> list[str]:
    """Enumerate existing projects only within an established organization.

    CEO visibility is organization-wide; Leads see team/assigned projects;
    other roles retain their assigned scope. Missing tenant provenance fails
    closed rather than turning a role, team label or stale assignment into access.
    """
    organization = user.get("org_id")
    if not isinstance(organization, str) or not organization.strip():
        return []
    query: dict = {"org_id": organization}
    assigned = [p for p in user.get("project_ids", []) or [] if isinstance(p, str) and p]
    role = _role(user)
    if role == "LEAD":
        scope = [{"id": {"$in": assigned}}]
        if user.get("team_id"):
            scope.append({"team_id": user["team_id"]})
        query["$or"] = scope
    elif role != "CEO":
        query["id"] = {"$in": assigned}
    projects = await _project_repo.find_all(query)
    return sorted({p["id"] for p in projects if isinstance(p.get("id"), str)
                   and p.get("org_id") == organization
                   and p.get("organization_id", organization) == organization})


async def get_readable_project_ids(user: dict) -> list[str]:
    """Projects whose delivery evidence the caller may view: accessible ones, plus
    their team's for engineers (the rule verify_project_access uses for reads).

    For reads only. Approvals, releases and changes use get_accessible_project_ids.
    """
    projects = await get_accessible_project_ids(user)
    team, organization = user.get("team_id"), user.get("org_id")
    if (_role(user) not in LEAD_MANAGED_ROLES or not isinstance(team, str) or not team
            or not isinstance(organization, str) or not organization.strip()):
        return projects
    rows = await _project_repo.find_all({"org_id": organization, "team_id": team})
    return sorted({*projects, *(p["id"] for p in rows if isinstance(p.get("id"), str) and p.get("team_id") == team
                                and p.get("org_id") == organization
                                and p.get("organization_id", organization) == organization)})


def code_quality_tenant_filter(user: dict) -> dict:
    """Legacy records inherit their project tenant; explicit conflicts never do."""
    return {"$and": [{"$or": [{key: {"$exists": False}},
                     {key: {"$eq": user.get("org_id"), "$not": {"$type": "array"}}}]}
                     for key in ("org_id", "organization_id")]}


async def verify_code_quality_access(user: dict, project_id: str, record: dict | None = None,
                                     *, read: bool = False) -> None:
    """Technical evidence uses current project scope; ``read`` also admits the project's team."""
    role = _role(user)
    allowed = get_user_permissions(role, user.get("is_admin", False), user.get("designation"))
    view_rights = {Permission.VIEW_CODE_QUALITY, Permission.VIEW_PROJECT_DATA, Permission.VIEW_ALL_DATA}
    if (role == "HR" or not allowed.intersection(view_rights)
            or not isinstance(project_id, str) or not project_id
            or record is not None and any(key in record and record[key] != user.get("org_id")
                                         for key in ("org_id", "organization_id"))):
        raise HTTPException(status_code=403, detail="Access denied")
    if project_id not in await (get_readable_project_ids if read else get_accessible_project_ids)(user):
        raise HTTPException(status_code=403, detail="This needs membership of the project. "
                                                    "Ask its PM or an administrator to add you as a member.")
