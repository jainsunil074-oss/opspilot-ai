"""FastAPI dependencies: DB session, authentication, role-based authorization."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.core.config import Settings, get_settings
from backend.core.exceptions import ForbiddenError, UnauthorizedError
from backend.core.security import decode_access_token
from backend.schemas.common import Role
from database.models import User
from database.session import get_session_factory

_bearer = HTTPBearer(auto_error=False)
_ROLE_RANK = {Role.VIEWER: 0, Role.ENGINEER: 1, Role.ADMIN: 2}


def get_db() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def settings_dep() -> Settings:
    return get_settings()


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Authentication required")
    claims = decode_access_token(credentials.credentials)
    try:
        user_id = uuid.UUID(str(claims["sub"]))
    except ValueError as exc:
        raise UnauthorizedError("Invalid token subject") from exc
    user = db.get(User, user_id)
    if user is None or not user.is_active or str(user.tenant_id) != claims["tid"]:
        raise UnauthorizedError("User is inactive or no longer exists")
    return user


def require_role(minimum: Role) -> Callable[[User], User]:
    def _dep(user: User = Depends(get_current_user)) -> User:
        if _ROLE_RANK[Role(user.role)] < _ROLE_RANK[minimum]:
            raise ForbiddenError(f"Requires role '{minimum.value}' or higher")
        return user

    return _dep


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None
