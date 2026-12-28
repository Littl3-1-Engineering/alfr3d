"""FastAPI auth dependencies: get_current_user_optional / require_auth / require_permission.

Design (todo/todo_auth_rbac.md): reads need a signed-in user of any role, enforced for all GET
routes at once by auth/read_gate.py, so they stay undecorated here. Every write route
(POST/PUT/DELETE) is wrapped with `Depends(require_permission(resource, action))` -- 401 if no or
an invalid token, 403 if authenticated but the role lacks the grant for that resource+action.
"""

from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from auth import jwt_utils, permissions
from auth.read_gate import SCREEN_HEADER, shared_screen_header
from common import card_audience

# auto_error=False: a missing Authorization header must fall through to
# get_current_user_optional() returning None (anonymous), not an automatic 403 from
# HTTPBearer itself.
_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class CurrentUser:
    id: int
    type: str


def get_current_user_optional(
    credentials: HTTPAuthorizationCredentials = Depends(_bearer_scheme),
):
    if credentials is None:
        return None
    payload = jwt_utils.decode_access_token(credentials.credentials)
    if payload is None:
        return None
    return CurrentUser(id=int(payload["sub"]), type=payload["type"])


def get_viewer(
    user: CurrentUser = Depends(get_current_user_optional),
    screen: str = Header(default=None, alias=SCREEN_HEADER),
):
    """Whose view of the house a read is for (common/card_audience.py)."""
    if user is None:
        return card_audience.SHARED_SCREEN
    return card_audience.viewer_for(user.id, user.type, shared_screen_header(screen))


def require_auth(user: CurrentUser = Depends(get_current_user_optional)):
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


def require_permission(resource, action="*"):
    """Returns a FastAPI dependency: 401 if unauthenticated, 403 if the authenticated user's
    role lacks this resource+action grant per auth/permissions.py's matrix."""

    def _dependency(user: CurrentUser = Depends(get_current_user_optional)):
        if user is None:
            raise HTTPException(status_code=401, detail="Authentication required")
        if not permissions.is_allowed(resource, action, user.type):
            raise HTTPException(status_code=403, detail="Not permitted")
        return user

    return _dependency
