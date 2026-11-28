"""Admin bootstrap and the opt-in ADMIN_RESET_ON_START recovery switch."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from backend.core.config import Settings, get_settings
from backend.core.security import verify_password
from backend.services.bootstrap import ensure_bootstrap_admin
from database.models import AuditLog, User
from database.session import get_session_factory

pytestmark = pytest.mark.db


def settings(**overrides: object) -> Settings:
    return Settings(**{**get_settings().model_dump(), **overrides})


def admin(email: str) -> User | None:
    with get_session_factory()() as db:
        return db.scalar(select(User).where(User.email == email))


def test_admin_env_only_applies_on_first_start(clean_db: None) -> None:
    factory = get_session_factory()
    ensure_bootstrap_admin(
        factory, settings(admin_email="First@Acme.io", admin_password="First-Pass-123")
    )
    ensure_bootstrap_admin(
        factory, settings(admin_email="second@acme.io", admin_password="Second-Pass-123")
    )
    first = admin("first@acme.io")  # email normalised to lower case
    assert first is not None and verify_password("First-Pass-123", first.password_hash)
    assert admin("second@acme.io") is None


def test_reset_on_start_recovers_locked_out_admin(clean_db: None) -> None:
    factory = get_session_factory()
    ensure_bootstrap_admin(
        factory, settings(admin_email="admin@opspilot.local", admin_password="Unknown-Pass-1")
    )
    with factory() as db, db.begin():
        db.execute(User.__table__.update().values(is_active=False, role="viewer"))

    # Reset to a NEW email: creates it as admin in the existing tenant.
    ensure_bootstrap_admin(
        factory,
        settings(
            admin_email="ops@acme.io", admin_password="Recovered-Pass-1", admin_reset_on_start=True
        ),
    )
    new_admin = admin("ops@acme.io")
    assert new_admin is not None and new_admin.role == "admin" and new_admin.is_active
    assert verify_password("Recovered-Pass-1", new_admin.password_hash)

    # Reset the EXISTING email: password replaced, re-activated, re-promoted.
    ensure_bootstrap_admin(
        factory,
        settings(
            admin_email="admin@opspilot.local",
            admin_password="Another-Pass-12",
            admin_reset_on_start=True,
        ),
    )
    old = admin("admin@opspilot.local")
    assert old is not None and old.is_active and old.role == "admin"
    assert verify_password("Another-Pass-12", old.password_hash)
    assert old.tenant_id == new_admin.tenant_id
    with factory() as db:
        assert (
            db.scalar(select(func.count()).where(AuditLog.action == "auth.admin_reset_on_start"))
            == 2
        )


def test_production_rejects_short_admin_password() -> None:
    with pytest.raises(ValueError, match="at least 10 characters"):
        Settings(app_env="production", secret_key="s" * 40, admin_password="")
    with pytest.raises(ValueError, match="at least 10 characters"):
        Settings(app_env="production", secret_key="s" * 40, admin_password="short")
