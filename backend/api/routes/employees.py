"""
Employee Management API Routes
HR and Admin functionality for managing employees.
"""

from fastapi import APIRouter, HTTPException, Depends, Body, Query
from fastapi.responses import JSONResponse
from typing import List, Optional, Union
from datetime import datetime, timezone
from pydantic import BaseModel, EmailStr, field_validator, model_validator
from repositories.user_repository import UserRepository
from core.config import settings
from core.dependencies import get_current_user, require_admin
from core.permissions import HR_DESIGNATIONS, OrganizationalRole, Permission, get_user_permissions
from core.security import hash_password, validate_password_strength, verify_password
from core.audit import log_audit, AuditAction
from core.authorization import organization_employee_ids, team_member_ids
from domain.schemas.hr_views import EmployeeHRView
from domain.services import employee_change_service as changes


def _hr_scope(user: dict) -> dict:
    """HR and admins work inside their own organisation; with no organisation, only on themselves (fail closed)."""
    return {"org_id": user["org_id"]} if user.get("org_id") else {"employee_id": user.get("employee_id")}


def _org_scoped(user: dict) -> bool:
    """HR and platform admins manage people, so both are held to their organisation."""
    return user.get("role", "").upper() in ("HR", "ADMIN") or bool(user.get("is_admin"))


def _refuse_admin_role_from_non_admin(user: dict, role: Optional[str]) -> None:
    """Only a platform admin may make someone a Platform Administrator."""
    if (role or "").upper() == "ADMIN" and not user.get("is_admin", False):
        raise HTTPException(status_code=403, detail="Only admins can assign the Platform Administrator role")


def _hidden_from_hr(user: dict, employee: dict) -> bool:
    """True when an HR or admin caller may not see this employee (outside their scope)."""
    if not _org_scoped(user):
        return False
    return any(employee.get(key) != value for key, value in _hr_scope(user).items())


def _known_role(role: Optional[str]) -> Optional[str]:
    """A blank or unknown role leaves the person with no menu and no permissions, so refuse it."""
    if role is None:
        return None
    if role.strip().upper() not in {r.value for r in OrganizationalRole}:
        raise ValueError(f"Unknown role '{role}'")
    return role.strip().upper()

router = APIRouter()


class EmployeeCreate(BaseModel):
    """Request model for creating a new employee."""
    employee_id: str
    name: str
    email: EmailStr
    role: str  # CEO|HR|PM|LEAD|DEVELOPER|DEVOPS|QA|ADMIN
    @field_validator("role")
    @classmethod
    def _role_is_known(cls, value):
        return _known_role(value)

    dept: str
    # `password` remains accepted for older API clients. New clients should
    # provide separate credentials so the two authentication factors differ.
    password: Optional[str] = None
    organisation_password: Optional[str] = None
    employee_password: Optional[str] = None
    github_username: Optional[str] = None
    team_id: Optional[str] = None
    is_admin: bool = False
    designation: Optional[str] = None  # CR-009: HR specialism code, HR role only

    @model_validator(mode="after")
    def validate_credentials(self):
        organisation_password = self.organisation_password or self.password
        employee_password = self.employee_password or self.password
        if not organisation_password or not employee_password:
            raise ValueError(
                "Organisation and employee passwords are required"
            )
        for label, value in (
            ("Organisation", organisation_password),
            ("Employee", employee_password),
        ):
            valid, message = validate_password_strength(value)
            if not valid:
                raise ValueError(f"{label} password: {message}")
        if self.organisation_password and self.employee_password:
            if self.organisation_password == self.employee_password:
                raise ValueError(
                    "Organisation and employee passwords must be different"
                )
        self.organisation_password = organisation_password
        self.employee_password = employee_password
        return self


class EmployeeUpdate(BaseModel):
    """Request model for updating an employee."""
    name: Optional[str] = None
    email: Optional[EmailStr] = None
    role: Optional[str] = None
    @field_validator("role")
    @classmethod
    def _role_is_known(cls, value):
        return _known_role(value)

    dept: Optional[str] = None
    github_username: Optional[str] = None
    team_id: Optional[str] = None
    is_admin: Optional[bool] = None
    is_active: Optional[bool] = None
    designation: Optional[str] = None  # CR-009: send null or "" to clear


class EmployeeResponse(BaseModel):
    """Response model for employee data."""
    employee_id: str
    name: str
    email: str
    role: str
    dept: str
    github_username: Optional[str] = None
    team_id: Optional[str] = None
    is_active: bool
    is_admin: bool
    designation: Optional[str] = None
    created_at: Optional[str] = None


def _check_designation(user: dict, role: str, designation: Optional[str]) -> Optional[str]:
    """CR-009: validate an HR designation and who may assign it.

    Returns the normalised code, or None for "no designation" (HR generalist).
    """
    code = (designation or "").strip().upper() or None
    permissions = get_user_permissions(
        user.get('role', '').upper(), user.get('is_admin', False), user.get('designation'))
    if Permission.MANAGE_HR_DESIGNATIONS not in permissions:
        raise HTTPException(status_code=403, detail="Only admins and HR Managers can assign HR designations")
    if code is None:
        return None
    if code not in HR_DESIGNATIONS:
        raise HTTPException(status_code=422, detail=f"Unknown HR designation. Use one of: {', '.join(HR_DESIGNATIONS)}")
    if (role or "").upper() != "HR":
        raise HTTPException(status_code=422, detail="Only HR employees can have an HR designation")
    return code


@router.post("/", response_model=Union[EmployeeResponse, EmployeeHRView], status_code=201)
async def create_employee(
    employee: EmployeeCreate,
    user: dict = Depends(get_current_user)
):
    """
    Create a new employee.

    **Required Permission:** MANAGE_EMPLOYEES (HR or ADMIN)

    Creates employee account with:
    - Basic information (name, email, role, dept)
    - Authentication credentials (password is hashed)
    - Optional GitHub username for integration
    - Optional team assignment
    - Admin status (can only be set by existing admins)

    **HR users receive filtered response without technical fields.**
    """
    # Check permission
    user_permissions = get_user_permissions(
        user.get('role', '').upper(),
        user.get('is_admin', False),
        user.get('designation')
    )

    if Permission.MANAGE_EMPLOYEES not in user_permissions:
        raise HTTPException(
            status_code=403,
            detail="Insufficient permissions. Only HR or ADMIN can create employees."
        )

    # Policy checks run before any lookup so a forbidden request never reveals
    # whether an employee ID or email already exists.
    # Protect CEO role from creation through employee administration
    if employee.role.upper() == "CEO":
        raise HTTPException(
            status_code=403,
            detail="Cannot create a CEO account through employee administration."
        )

    _refuse_admin_role_from_non_admin(user, employee.role)

    # Only admins can create admins
    if employee.is_admin and not user.get('is_admin', False):
        raise HTTPException(
            status_code=403,
            detail="Only admins can create admin accounts"
        )
    # CR-010: admin rights are granted after creation, through two-person approval.
    if employee.is_admin:
        raise HTTPException(
            status_code=422,
            detail="Create the account first, then request admin rights for it (two-person approval).",
        )

    designation = (
        _check_designation(user, employee.role, employee.designation)
        if "designation" in employee.model_fields_set and employee.designation not in (None, "")
        else None
    )

    try:
        repo = UserRepository()

        # Check if employee_id or email already exists
        existing = await repo.find_by_employee_id(employee.employee_id)
        if existing:
            raise HTTPException(
                status_code=400,
                detail=f"Employee ID {employee.employee_id} already exists"
            )

        existing = await repo.find_by_email(employee.email)
        if existing:
            raise HTTPException(
                status_code=400,
                detail=f"Email {employee.email} already exists"
            )

        # Create employee document
        employee_doc = {
            "employee_id": employee.employee_id,
            "name": employee.name,
            "email": employee.email,
            "role": employee.role.upper(),
            "dept": employee.dept,
            "organisation_password": hash_password(employee.organisation_password),
            "employee_password": hash_password(employee.employee_password),
            "github_username": employee.github_username,
            "team_id": employee.team_id,
            "is_active": True,
            "is_admin": employee.is_admin,
            "designation": designation,
            # New employees join the creator's organisation (E2E finding:
            # nothing set org_id, so organisation-scoped features refused everyone).
            "org_id": user.get("org_id") or settings.DEFAULT_ORG_ID,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "created_by": user.get('employee_id')
        }

        await repo.insert(employee_doc)

        # Audit log
        await log_audit(
            action=AuditAction.USER_CREATED,
            actor=user,
            resource_type="employee",
            resource_id=employee.employee_id,
            details={"role": employee.role, "dept": employee.dept, "designation": designation}
        )

        # Return filtered view for HR users
        if user.get('role', '').upper() == 'HR':
            return EmployeeHRView.from_employee(employee_doc)

        return EmployeeResponse(
            employee_id=employee.employee_id,
            name=employee.name,
            email=employee.email,
            role=employee.role.upper(),
            dept=employee.dept,
            github_username=employee.github_username,
            team_id=employee.team_id,
            is_active=True,
            is_admin=employee.is_admin,
            designation=designation,
            created_at=employee_doc["created_at"]
        )

    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/", response_model=Union[List[EmployeeResponse], List[EmployeeHRView]])
async def list_employees(
    role: Optional[str] = Query(None, description="Filter by role"),
    dept: Optional[str] = Query(None, description="Filter by department"),
    team_id: Optional[str] = Query(None, description="Filter by team"),
    is_active: Optional[bool] = Query(None, description="Filter by active status"),
    limit: int = Query(100, ge=1, le=1000),
    user: dict = Depends(get_current_user)
):
    """
    List all employees with optional filters.

    **Required Permission:** VIEW_ORGANIZATION_DATA (HR, CEO, or ADMIN)

    Returns list of employees matching the filters.
    **HR users receive filtered response without technical fields.**
    """
    # Check permission
    user_permissions = get_user_permissions(
        user.get('role', '').upper(),
        user.get('is_admin', False),
        user.get('designation')
    )

    if not (
        Permission.VIEW_ORGANIZATION_DATA in user_permissions
        or Permission.VIEW_PROJECT_DATA in user_permissions
        or Permission.VIEW_TEAM_DATA in user_permissions
        or Permission.VIEW_EMPLOYEE_DIRECTORY in user_permissions
    ):
        raise HTTPException(
            status_code=403,
            detail="Insufficient permissions to view employees."
        )

    try:
        repo = UserRepository()

        # Build filter
        filter_query = {}
        if role:
            filter_query["role"] = role.upper()
        if dept:
            filter_query["dept"] = dept
        if team_id:
            filter_query["team_id"] = team_id
        if is_active is not None:
            filter_query["is_active"] = is_active

        # Authorization: LEAD can only see their own team
        if user.get("role", "").upper() == "LEAD":
            if not user.get("team_id"):
                return []  # a None filter would match every unassigned account
            filter_query["team_id"] = user["team_id"]
        # Every directory reader stays inside their own organisation.
        filter_query.update(_hr_scope(user))

        # Get employees
        employees = await repo.find_all(filter_query)

        # Return filtered view for HR users
        if user.get('role', '').upper() == 'HR':
            return [EmployeeHRView.from_employee(emp) for emp in employees]

        return [
            EmployeeResponse(
                employee_id=emp.get("employee_id", ""),
                name=emp.get("name", "Unknown"),
                email=emp.get("email", ""),
                role=emp.get("role", "DEVELOPER"),
                dept=(
                    "Executive" if emp.get("role", "").upper() == "CEO" and emp.get("dept") in ("Engineering", "", None)
                    else "People & Culture" if emp.get("role", "").upper() == "HR" and emp.get("dept") in ("Engineering", "", None)
                    else emp.get("dept", "Engineering")
                ),
                github_username=emp.get("github_username"),
                team_id=emp.get("team_id"),
                is_active=emp.get("is_active", True),
                is_admin=emp.get("is_admin", False),
                designation=emp.get("designation"),
                created_at=emp.get("created_at")
            )
            for emp in employees
        ]

    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{employee_id}", response_model=Union[EmployeeResponse, EmployeeHRView])
async def get_employee(
    employee_id: str,
    user: dict = Depends(get_current_user)
):
    """
    Get employee details by ID.

    **Permission Check:**
    - Own data: Any authenticated user
    - Other's data: Requires VIEW_ORGANIZATION_DATA (HR, CEO, ADMIN)

    **HR users receive filtered response without technical fields.**
    """
    # Check if viewing own data
    is_own_data = employee_id == user.get('employee_id')

    if not is_own_data:
        # Check permission for viewing others' data
        user_permissions = get_user_permissions(
            user.get('role', '').upper(),
            user.get('is_admin', False),
            user.get('designation')
        )

        # E2E check: employee managers (HR, admins) can open the records they
        # edit and deactivate, not only the directory holders.
        if not (
            Permission.VIEW_ORGANIZATION_DATA in user_permissions
            or Permission.VIEW_EMPLOYEE_DIRECTORY in user_permissions
            or Permission.MANAGE_EMPLOYEES in user_permissions
            # Leads open the profiles of the people they manage (same org, fail closed).
            or (Permission.VIEW_TEAM_DATA in user_permissions and employee_id in await team_member_ids(user))
        ):
            raise HTTPException(
                status_code=403,
                detail="Insufficient permissions to view other employees' data"
            )
        if employee_id not in await organization_employee_ids(user):
            raise HTTPException(status_code=404, detail="Employee not found")

    try:
        repo = UserRepository()
        employee = await repo.find_by_employee_id(employee_id)

        if not employee or _hidden_from_hr(user, employee):
            raise HTTPException(
                status_code=404,
                detail=f"Employee {employee_id} not found"
            )

        # Return filtered view for HR users
        if user.get('role', '').upper() == 'HR':
            return EmployeeHRView.from_employee(employee)

        return EmployeeResponse(
            employee_id=employee.get("employee_id", ""),
            name=employee.get("name", "Unknown"),
            email=employee.get("email", ""),
            role=employee.get("role", "DEVELOPER"),
            dept=employee.get("dept", "Engineering"),
            github_username=employee.get("github_username"),
            team_id=employee.get("team_id"),
            is_active=employee.get("is_active", True),
            is_admin=employee.get("is_admin", False),
            designation=employee.get("designation"),
            created_at=employee.get("created_at")
        )

    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Internal server error")


@router.put("/{employee_id}", response_model=EmployeeResponse)
async def update_employee(
    employee_id: str,
    updates: EmployeeUpdate,
    user: dict = Depends(get_current_user)
):
    """
    Update employee information.

    **Required Permission:** MANAGE_EMPLOYEES (HR or ADMIN)

    Updates employee details. Only admins can change admin status.
    """
    # Check permission
    user_permissions = get_user_permissions(
        user.get('role', '').upper(),
        user.get('is_admin', False),
        user.get('designation')
    )

    if Permission.MANAGE_EMPLOYEES not in user_permissions:
        raise HTTPException(
            status_code=403,
            detail="Insufficient permissions. Only HR or ADMIN can update employees."
        )

    try:
        repo = UserRepository()

        # Get existing employee
        employee = await repo.find_by_employee_id(employee_id)
        if not employee or _hidden_from_hr(user, employee):
            raise HTTPException(
                status_code=404,
                detail=f"Employee {employee_id} not found"
            )

        # Protect CEO account: HR cannot modify the CEO's profile or account
        is_acting_admin = user.get('is_admin', False) or user.get('role', '').upper() == 'CEO'
        if employee.get("role", "").upper() == "CEO" and not is_acting_admin:
            raise HTTPException(
                status_code=403,
                detail="The CEO account cannot be modified by HR."
            )

        _refuse_admin_role_from_non_admin(user, updates.role)

        # Prevent assigning or elevating to CEO role
        if updates.role is not None and updates.role.upper() == "CEO":
            raise HTTPException(
                status_code=403,
                detail="Cannot assign or promote an employee to CEO through employee administration."
            )

        # HR cannot directly modify engineering team membership
        if updates.team_id is not None and user.get('role', '').upper() == 'HR':
            raise HTTPException(
                status_code=403,
                detail="HR cannot directly modify engineering team membership. Team transfers must be processed through the organizational transfer workflow."
            )

        # Build update dict (only include provided fields)
        update_data = {}
        if updates.name is not None:
            update_data["name"] = updates.name
        if updates.email is not None:
            # Check if new email is already taken
            existing = await repo.find_by_email(updates.email)
            if existing and existing.get("employee_id") != employee_id:
                raise HTTPException(
                    status_code=400,
                    detail=f"Email {updates.email} is already taken"
                )
            update_data["email"] = updates.email
        if updates.role is not None:
            update_data["role"] = updates.role.upper()
        if updates.dept is not None:
            update_data["dept"] = updates.dept
        if updates.github_username is not None:
            update_data["github_username"] = updates.github_username
        if updates.team_id is not None:
            update_data["team_id"] = updates.team_id
        if updates.is_active is not None and updates.is_active != employee.get("is_active", True):
            # CR-008: activating or deactivating is an admin action with the
            # same protections as DELETE (not the CEO account, not yourself).
            if not user.get('is_admin', False):
                raise HTTPException(
                    status_code=403,
                    detail="Only admins can activate or deactivate accounts"
                )
            if employee.get("role", "").upper() == "CEO":
                raise HTTPException(status_code=403, detail="The CEO account cannot be deactivated.")
            if employee_id == user.get("employee_id"):
                raise HTTPException(status_code=400, detail="You cannot change the active status of your own account.")
            if not updates.is_active:
                await _refuse_if_last_admin(repo, employee)
            update_data["is_active"] = updates.is_active

        # Only admins can change admin status
        if updates.is_admin is not None:
            if not user.get('is_admin', False):
                raise HTTPException(
                    status_code=403,
                    detail="Only admins can change admin status"
                )
            if not updates.is_admin:
                await _refuse_if_last_admin(repo, employee)  # CR-008
            update_data["is_admin"] = updates.is_admin

        # CR-010: admin rights, role and active status go through two-person
        # approval; everything else in the same edit applies now.
        covered = changes.covered_changes(employee, update_data)

        # CR-009: HR designations, checked against the current role (a role
        # change clears the designation when it is applied). Setting one needs
        # MANAGE_HR_DESIGNATIONS and is never allowed on your own account.
        current_role = (employee.get("role") or "").upper()
        old_designation = employee.get("designation")
        if "designation" in updates.model_fields_set:
            if employee_id == user.get("employee_id"):
                raise HTTPException(status_code=403, detail="You cannot change your own HR designation")
            update_data["designation"] = _check_designation(user, current_role, updates.designation)

        if not update_data and not covered:
            raise HTTPException(
                status_code=400,
                detail="No updates provided"
            )

        if update_data:
            update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
            update_data["updated_by"] = user.get('employee_id')
            await repo.update_one(
                {"employee_id": employee_id},
                {"$set": update_data}
            )

        if "designation" in update_data and update_data["designation"] != old_designation:
            await log_audit(
                action=AuditAction.USER_UPDATED, actor=user, resource_type="employee", resource_id=employee_id,
                details={"field": "designation", "old": old_designation, "new": update_data["designation"]},
            )

        pending = None
        if covered:
            result = await changes.request_or_apply(repo, await repo.find_by_employee_id(employee_id), covered, user)
            if result["status"] == "pending_approval":
                pending = result

        # Get updated employee
        updated_employee = await repo.find_by_employee_id(employee_id)

        response = EmployeeResponse(
            employee_id=updated_employee.get("employee_id", ""),
            name=updated_employee.get("name", "Unknown"),
            email=updated_employee.get("email", ""),
            role=updated_employee.get("role", "DEVELOPER"),
            dept=updated_employee.get("dept", "Engineering"),
            github_username=updated_employee.get("github_username"),
            team_id=updated_employee.get("team_id"),
            is_active=updated_employee.get("is_active", True),
            is_admin=updated_employee.get("is_admin", False),
            designation=updated_employee.get("designation"),
            created_at=updated_employee.get("created_at")
        )
        if pending:
            return JSONResponse(status_code=202, content={**pending, "employee": response.model_dump()})
        return response

    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Internal server error")


_refuse_if_last_admin = changes.refuse_if_last_admin  # moved to the CR-010 service


class PasswordReset(BaseModel):
    """New sign-in passwords set by an admin; send one or both."""
    organisation_password: Optional[str] = None
    employee_password: Optional[str] = None

    @model_validator(mode="after")
    def validate_passwords(self):
        given = [(label, value) for label, value in (("Organisation", self.organisation_password),
                                                     ("Employee", self.employee_password)) if value]
        if not given:
            raise ValueError("Provide a new organisation or employee password")
        for label, value in given:
            valid, message = validate_password_strength(value)
            if not valid:
                raise ValueError(f"{label} password: {message}")
        if self.organisation_password and self.organisation_password == self.employee_password:
            raise ValueError("Organisation and employee passwords must be different")
        return self


@router.post("/{employee_id}/reset-password")
async def reset_employee_password(
    employee_id: str,
    passwords: PasswordReset,
    user: dict = Depends(require_admin())
):
    """
    Set new sign-in passwords for an employee and sign out their sessions.

    **Required Permission:** ADMIN only. Not for your own account, the CEO or
    another admin: taking over an admin account would bypass two-person approval.
    """
    repo = UserRepository()
    employee = await repo.find_by_employee_id(employee_id)
    if not employee or _hidden_from_hr(user, employee):
        raise HTTPException(status_code=404, detail=f"Employee {employee_id} not found")
    if employee_id == user.get("employee_id"):
        raise HTTPException(status_code=400, detail="You cannot reset your own password here.")
    if employee.get("role", "").upper() == "CEO" or employee.get("is_admin", False):
        raise HTTPException(status_code=403, detail="CEO and admin passwords cannot be reset by another admin.")

    other = employee.get("employee_password") if passwords.organisation_password else employee.get("organisation_password")
    new = passwords.organisation_password or passwords.employee_password
    if not (passwords.organisation_password and passwords.employee_password) and other and verify_password(new, other):
        raise HTTPException(status_code=422, detail="Organisation and employee passwords must be different")

    update = {"password_changed_at": int(datetime.now(timezone.utc).timestamp()),
              "updated_at": datetime.now(timezone.utc).isoformat(), "updated_by": user.get("employee_id")}
    for field in ("organisation_password", "employee_password"):
        if getattr(passwords, field):
            update[field] = hash_password(getattr(passwords, field))
    await repo.update_one({"employee_id": employee_id}, {"$set": update})
    await log_audit(
        action=AuditAction.PASSWORD_RESET, actor=user, resource_type="employee", resource_id=employee_id,
        details={"fields": sorted(f for f in ("organisation_password", "employee_password") if f in update)},
    )
    return {"message": f"Password reset for {employee_id}; their open sessions are signed out"}


@router.delete("/{employee_id}")
async def delete_employee(
    employee_id: str,
    user: dict = Depends(require_admin())
):
    """
    Delete (deactivate) an employee.

    **Required Permission:** ADMIN only

    This actually deactivates the employee rather than deleting.
    Use for offboarding employees.
    """
    try:
        repo = UserRepository()

        # Get employee
        employee = await repo.find_by_employee_id(employee_id)
        if not employee or _hidden_from_hr(user, employee):
            raise HTTPException(
                status_code=404,
                detail=f"Employee {employee_id} not found"
            )

        if employee.get("role", "").upper() == "CEO":
            raise HTTPException(
                status_code=403,
                detail="The CEO account cannot be deactivated."
            )

        if employee_id == user.get("employee_id"):
            raise HTTPException(
                status_code=400,
                detail="You cannot deactivate your own account."
            )

        await _refuse_if_last_admin(repo, employee)  # CR-008

        if employee.get("is_active", True) is False:
            return {"message": f"Employee {employee_id} is already inactive"}

        # CR-010: deactivation is confirmed by a second admin when one exists.
        result = await changes.request_or_apply(repo, employee, {"is_active": False}, user)
        if result["status"] == "pending_approval":
            return JSONResponse(status_code=202, content={
                **result, "message": f"Deactivation of {employee_id} sent for approval ({result['approval_id']})"})
        return {"message": f"Employee {employee_id} deactivated successfully", **result}

    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/{employee_id}/assign-team")
async def assign_employee_to_team(
    employee_id: str,
    team_id: str = Body(..., embed=True),
    user: dict = Depends(get_current_user)
):
    """
    Assign an employee to a team.

    **Required Permission:** ASSIGN_PROJECT (ADMIN or HR)
    """
    # Check permission
    user_permissions = get_user_permissions(
        user.get('role', '').upper(),
        user.get('is_admin', False),
        user.get('designation')
    )

    if Permission.ASSIGN_PROJECT not in user_permissions:
        raise HTTPException(
            status_code=403,
            detail="Insufficient permissions to assign teams"
        )

    try:
        repo = UserRepository()

        employee = await repo.find_by_employee_id(employee_id)
        if not employee or _hidden_from_hr(user, employee):
            raise HTTPException(status_code=404, detail=f"Employee {employee_id} not found")

        # Update employee's team
        result = await repo.update_one(
            {"employee_id": employee_id},
            {
                "$set": {
                    "team_id": team_id,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "updated_by": user.get('employee_id')
                }
            }
        )

        if result.matched_count == 0:
            raise HTTPException(
                status_code=404,
                detail=f"Employee {employee_id} not found"
            )

        return {"message": f"Employee {employee_id} assigned to team {team_id}"}

    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Internal server error")
