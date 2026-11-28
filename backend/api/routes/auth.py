from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.deps import client_ip, get_current_user, get_db, require_role
from backend.core.exceptions import ConflictError, UnauthorizedError
from backend.core.security import create_access_token, hash_password, verify_password
from backend.schemas.api import LoginRequest, TokenResponse, UserCreate, UserOut
from backend.schemas.common import ApiResponse, Role, ok
from backend.services.audit import record_audit
from database.models import User

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Constant-time-ish: verify against a dummy hash when the user doesn't exist.
_DUMMY_HASH = hash_password("dummy-password-for-timing")


@router.post("/login", response_model=ApiResponse[TokenResponse])
def login(
    body: LoginRequest, request: Request, db: Session = Depends(get_db)
) -> ApiResponse[TokenResponse]:
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    valid = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    if not user or not valid or not user.is_active:
        record_audit(
            db,
            "auth.login_failed",
            tenant_id=user.tenant_id if user else None,
            details={"email_domain": body.email.split("@")[-1]},
            ip_address=client_ip(request),
        )
        db.commit()
        raise UnauthorizedError("Invalid email or password")
    user.last_login_at = datetime.now(UTC)
    token, expires_in = create_access_token(
        str(user.id), tenant_id=str(user.tenant_id), role=user.role
    )
    record_audit(
        db, "auth.login", tenant_id=user.tenant_id, user_id=user.id, ip_address=client_ip(request)
    )
    return ok(
        TokenResponse(access_token=token, expires_in=expires_in, user=UserOut.model_validate(user))
    )


@router.get("/me", response_model=ApiResponse[UserOut])
def me(user: User = Depends(get_current_user)) -> ApiResponse[UserOut]:
    return ok(UserOut.model_validate(user))


@router.post("/users", response_model=ApiResponse[UserOut], status_code=status.HTTP_201_CREATED)
def create_user(
    body: UserCreate,
    request: Request,
    admin: User = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> ApiResponse[UserOut]:
    if db.scalar(select(User.id).where(User.email == body.email.lower())):
        raise ConflictError("A user with this email already exists")
    user = User(
        tenant_id=admin.tenant_id,
        email=body.email.lower(),
        full_name=body.full_name,
        password_hash=hash_password(body.password),
        role=body.role.value,
    )
    db.add(user)
    db.flush()
    record_audit(
        db,
        "user.created",
        tenant_id=admin.tenant_id,
        user_id=admin.id,
        resource_type="user",
        resource_id=user.id,
        details={"role": body.role.value},
        ip_address=client_ip(request),
    )
    return ok(UserOut.model_validate(user))
