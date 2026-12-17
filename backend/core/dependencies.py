"""
FastAPI dependency injection.
Every protected route uses Depends(get_current_user).
Role-restricted routes use Depends(require_roles(...)).
Permission-restricted routes use Depends(require_permission(...)).
"""

from fastapi import Depends, HTTPException, Header, Request
from typing import Optional
from .security import decode_token, is_token_revoked, JWT_SESSION_VERSION
from .permissions import Permission, get_user_permissions
from pymongo.errors import PyMongoError
from repositories.user_repository import UserRepository
from domain.services.auth_service import AuthService
from .session_cookies import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE, csrf_valid


async def get_current_user(authorization: Optional[str] = Header(None), request: Request = None) -> dict:  # type: ignore[assignment]  # None only for direct calls
    """
    Validates Bearer JWT on every protected request.
    
    Args:
        authorization: Authorization header with Bearer token
    
    Returns:
        Decoded user payload dict containing:
            - sub: str (user ID)
            - employee_id: str
            - role: str (CEO|HR|PM|LEAD|DEVELOPER|DEVOPS|QA)
            - email: str
            - name: str
            - is_admin: bool (from system_access == "ADMIN")
            - team_id: Optional[str]
            - project_ids: Optional[List[str]]
    
    Raises:
        HTTPException 401: If token is invalid or expired
    
    Example:
        @router.get("/profile")
        async def get_profile(user: dict = Depends(get_current_user)):
            return {"employee_id": user["employee_id"]}
    """
    # SEC-05: browsers authenticate with the HttpOnly session cookie; API
    # clients keep sending Authorization: Bearer. Cookie-authenticated requests
    # that change state must echo the CSRF cookie in X-CSRF-Token.
    if not authorization and request is not None:
        cookie_token = request.cookies.get(SESSION_COOKIE)
        if cookie_token:
            if not csrf_valid(request.method, request.cookies.get(CSRF_COOKIE), request.headers.get(CSRF_HEADER)):
                raise HTTPException(status_code=403, detail="Missing or invalid CSRF token")
            authorization = f"Bearer {cookie_token}"
    if not authorization:
        raise HTTPException(status_code=401, detail="Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    try:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise ValueError("Bearer token required")
        token = token.strip()
        payload = decode_token(token)
        
        # Check if token has been revoked
        jti = payload.get('jti')
        employee_id = payload.get("employee_id")
        # Session identity is required so logout can revoke every accepted JWT.
        if (payload.get("session_version") != JWT_SESSION_VERSION
                or not isinstance(jti, str) or not jti or not payload.get("exp")
                or not isinstance(employee_id, str) or not employee_id
                or payload.get("sub") != employee_id):
            raise ValueError("Missing session identity")
        if await is_token_revoked(jti):
            raise HTTPException(
                status_code=401,
                detail="Token has been revoked",
                headers={"WWW-Authenticate": "Bearer"},
            )
        
        account = await UserRepository().find_by_employee_id(employee_id)
        if not account or not account.get("is_active", True):
            raise HTTPException(status_code=401, detail="Account is inactive or no longer exists")
        # A password reset signs out every session issued before it.
        if account.get("password_changed_at") and payload.get("iat", 0) < account["password_changed_at"]:
            raise HTTPException(status_code=401, detail="Password was reset; sign in again",
                                headers={"WWW-Authenticate": "Bearer"})
        # Rebuild rather than merge: removed authority fields must not survive
        # in an older signed token. Keep only session metadata from the JWT.
        principal = AuthService._token_payload(account)
        principal.update(jti=jti, exp=payload["exp"], session_version=JWT_SESSION_VERSION,
                         role=principal["organizational_role"],
                         is_admin=principal["system_access"] == "ADMIN")
        return principal
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    except PyMongoError:
        raise HTTPException(status_code=503, detail="Authentication temporarily unavailable")


async def get_current_user_optional(authorization: Optional[str] = Header(None),
                                    request: Request = None) -> Optional[dict]:  # type: ignore[assignment]
    """
    Optional authentication - returns user if authenticated, None otherwise.
    Useful for endpoints that work with or without authentication.
    
    Args:
        authorization: Optional Authorization header with Bearer token
    
    Returns:
        Decoded user payload dict or None
    """
    if not authorization and (request is None or not request.cookies.get(SESSION_COOKIE)):
        return None

    try:
        return await get_current_user(authorization, request)
    except HTTPException as exc:
        if exc.status_code == 401:
            return None
        raise


def require_roles(*roles: str):
    """
    Factory that returns a dependency enforcing role access.
    
    Args:
        *roles: Allowed role names (CEO, HR, PM, LEAD, DEVELOPER, DEVOPS, QA)
    
    Returns:
        Dependency function that validates user role
    
    Raises:
        HTTPException 403: If user role not in allowed roles
    
    Example:
        @router.get("/admin")
        async def admin_only(user: dict = Depends(require_roles("CEO", "HR"))):
            return {"message": "Admin access granted"}
    """
    async def _check(user: dict = Depends(get_current_user)) -> dict:
        # Check both role and organizational_role fields for compatibility
        user_role = user.get("role", user.get("organizational_role", "")).upper()
        allowed_roles = [r.upper() for r in roles]
        
        if user_role not in allowed_roles:
            raise HTTPException(
                status_code=403, 
                detail=f"Insufficient permissions. Required role: {', '.join(roles)} (user has: {user_role})"
            )
        return user

    return _check


def require_admin():
    """
    Dependency that requires admin access.
    
    Returns:
        Dependency function that validates admin status
    
    Raises:
        HTTPException 403: If user is not admin
    
    Example:
        @router.post("/admin/users")
        async def create_user(user: dict = Depends(require_admin())):
            return {"message": "Admin access granted"}
    """
    async def _check(user: dict = Depends(get_current_user)) -> dict:
        if not user.get("is_admin", False):
            raise HTTPException(
                status_code=403,
                detail="Admin access required"
            )
        return user

    return _check


def require_permission(*permissions: Permission):
    """
    Factory that returns a dependency enforcing permission-based access.
    
    This is the PRIMARY authorization mechanism. Use this instead of require_roles
    for granular permission checks.
    
    Args:
        *permissions: Required Permission enum values (user must have AT LEAST ONE)
    
    Returns:
        Dependency function that validates user has required permission(s)
    
    Raises:
        HTTPException 403: If user lacks all required permissions
    
    Example:
        @router.post("/projects")
        async def create_project(
            project: ProjectCreate,
            user: dict = Depends(require_permission(Permission.CREATE_PROJECT))
        ):
            return {"message": "Project created"}
    
    Example (multiple permissions - OR logic):
        @router.put("/tasks/{task_id}/status")
        async def update_status(
            task_id: str,
            user: dict = Depends(require_permission(
                Permission.MOVE_TASK, 
                Permission.TRANSITION_TASK
            ))
        ):
            # User needs EITHER MOVE_TASK OR TRANSITION_TASK
            return {"message": "Status updated"}
    """
    async def _check(user: dict = Depends(get_current_user)) -> dict:
        user_role = user.get("role", user.get("organizational_role", ""))
        is_admin = user.get("is_admin", False)
        
        # Get user's permissions based on role, admin status, and designation
        user_permissions = get_user_permissions(user_role, is_admin, user.get('designation'))
        
        # Check if user has at least one of the required permissions
        required_perms = set(permissions)
        if not required_perms.intersection(user_permissions):
            perm_names = ", ".join([p.value for p in permissions])
            raise HTTPException(
                status_code=403,
                detail=f"Insufficient permissions. Required: {perm_names}"
            )
        
        return user

    return _check


def require_all_permissions(*permissions: Permission):
    """
    Factory that returns a dependency enforcing ALL permissions are required (AND logic).
    
    Use this when user must have ALL listed permissions, not just one.
    
    Args:
        *permissions: Required Permission enum values (user must have ALL)
    
    Returns:
        Dependency function that validates user has all permissions
    
    Raises:
        HTTPException 403: If user lacks any required permission
    
    Example:
        @router.delete("/projects/{project_id}")
        async def delete_project(
            project_id: str,
            user: dict = Depends(require_all_permissions(
                Permission.MANAGE_PROJECTS,
                Permission.VIEW_AUDIT_LOGS
            ))
        ):
            # User needs BOTH permissions
            return {"message": "Project deleted"}
    """
    async def _check(user: dict = Depends(get_current_user)) -> dict:
        user_role = user.get("role", user.get("organizational_role", ""))
        is_admin = user.get("is_admin", False)
        
        # Get user's permissions
        user_permissions = get_user_permissions(user_role, is_admin, user.get('designation'))
        
        # Check if user has ALL required permissions
        required_perms = set(permissions)
        if not required_perms.issubset(user_permissions):
            missing = required_perms - user_permissions
            missing_names = ", ".join([p.value for p in missing])
            raise HTTPException(
                status_code=403,
                detail=f"Insufficient permissions. Missing: {missing_names}"
            )
        
        return user

    return _check
