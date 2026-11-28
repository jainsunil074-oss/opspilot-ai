"""First-start bootstrap: default tenant and admin account (credentials from environment)."""

from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.core.config import Settings
from backend.core.logging import get_logger
from backend.core.security import hash_password
from backend.schemas.common import Role
from backend.services.audit import record_audit
from database.models import Tenant, User

logger = get_logger(__name__)


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "default"


def _default_tenant(db: Session, settings: Settings) -> Tenant:
    slug = _slugify(settings.default_tenant_name)
    tenant = db.scalar(select(Tenant).where(Tenant.slug == slug)) or db.scalar(
        select(Tenant).order_by(Tenant.created_at)
    )
    if tenant is None:
        tenant = Tenant(name=settings.default_tenant_name, slug=slug)
        db.add(tenant)
        db.flush()
    return tenant


def _reset_admin(db: Session, settings: Settings) -> None:
    """Make ADMIN_EMAIL an active admin whose password is ADMIN_PASSWORD (create it if missing)."""
    email = settings.admin_email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    created = user is None
    if user is None:
        user = User(
            tenant_id=_default_tenant(db, settings).id,
            email=email,
            full_name="Administrator",
            password_hash="",
            role=Role.ADMIN.value,
        )
        db.add(user)
    user.password_hash = hash_password(settings.admin_password)
    user.role = Role.ADMIN.value
    user.is_active = True
    db.flush()
    record_audit(
        db,
        "auth.admin_reset_on_start",
        tenant_id=user.tenant_id,
        user_id=user.id,
        resource_type="user",
        resource_id=user.id,
        details={"created": created},
    )
    logger.warning(
        "bootstrap_admin_reset",
        extra={
            "email": email,
            "account_created": created,
            "action": "set ADMIN_RESET_ON_START=false now",
        },
    )


def ensure_bootstrap_admin(session_factory: sessionmaker[Session], settings: Settings) -> None:
    with session_factory() as db, db.begin():
        if settings.admin_reset_on_start:
            _reset_admin(db, settings)
            return
        users = db.scalar(select(func.count()).select_from(User)) or 0
        if users > 0:
            # ADMIN_* are only used for the very first account; say so to avoid lock-out confusion.
            logger.info(
                "bootstrap_admin_skipped",
                extra={
                    "existing_users": users,
                    "hint": "ADMIN_EMAIL/ADMIN_PASSWORD only apply on first start; "
                    "use ADMIN_RESET_ON_START=true to reset",
                },
            )
            return
        tenant = _default_tenant(db, settings)
        db.add(
            User(
                tenant_id=tenant.id,
                email=settings.admin_email.strip().lower(),
                full_name="Administrator",
                password_hash=hash_password(settings.admin_password),
                role=Role.ADMIN.value,
            )
        )
        logger.info(
            "bootstrap_admin_created", extra={"email": settings.admin_email.strip().lower()}
        )
