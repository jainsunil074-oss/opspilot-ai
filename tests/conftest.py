"""Shared fixtures. Unit tests need nothing; tests marked `db` need TEST_DATABASE_URL (set in compose)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

# Configure the app for tests BEFORE any backend module reads settings.
os.environ["APP_ENV"] = "test"
os.environ["RATE_LIMIT_PER_MINUTE"] = "100000"
os.environ["LOGIN_RATE_LIMIT_PER_MINUTE"] = "100000"
os.environ["OPENAI_API_KEY"] = ""  # never call a real LLM from automated tests
os.environ["LANGSMITH_TRACING"] = "false"
os.environ.pop("REDIS_URL", None)
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
if TEST_DATABASE_URL:
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL

import pytest

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "test-data" / "samples"
ADMIN_EMAIL = "admin@opspilot.local"
ADMIN_PASSWORD = "ChangeMe123!"


@pytest.fixture(scope="session")
def samples_dir() -> Path:
    return SAMPLES


@pytest.fixture(scope="session")
def migrated_db() -> Iterator[str]:
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not set; run inside docker compose")
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "database" / "migrations"))
    cfg.cmd_opts = type("Opts", (), {"x": [f"db_url={TEST_DATABASE_URL}"]})()  # type: ignore[assignment]
    # Exercise the full migration path both ways on every test session.
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield TEST_DATABASE_URL


@pytest.fixture
def clean_db(migrated_db: str) -> Iterator[None]:
    from sqlalchemy import text

    from database.models import Base
    from database.session import get_engine

    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def app_client(clean_db: None) -> Iterator[object]:
    from fastapi.testclient import TestClient

    from backend.main import create_app

    with TestClient(create_app()) as client:
        yield client


def auth_headers(
    client: object, email: str = ADMIN_EMAIL, password: str = ADMIN_PASSWORD
) -> dict[str, str]:
    response = client.post("/api/auth/login", json={"email": email, "password": password})  # type: ignore[attr-defined]
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['data']['access_token']}"}


@pytest.fixture
def admin_headers(app_client: object) -> dict[str, str]:
    return auth_headers(app_client)
