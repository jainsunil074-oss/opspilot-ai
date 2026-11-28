"""Shared fixtures. Unit tests need nothing; tests marked `db` need TEST_DATABASE_URL (set in compose)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

# Configure the app for tests BEFORE any backend module reads settings.
os.environ["APP_ENV"] = "test"
os.environ["RATE_LIMIT_PER_MINUTE"] = "100000"
os.environ["LOGIN_RATE_LIMIT_PER_MINUTE"] = "100000"
# Automated tests must never reach real LLM / Slack / JIRA, even if the container has a .env.
for _var in (
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "SLACK_BOT_TOKEN",
    "SLACK_CHANNEL_ID",
    "JIRA_BASE_URL",
    "JIRA_EMAIL",
    "JIRA_API_TOKEN",
    "JIRA_PROJECT_KEY",
    "LANGSMITH_API_KEY",
):
    os.environ[_var] = ""
os.environ["DEMO_MODE"] = "false"
os.environ["REQUIRE_APPROVAL"] = "true"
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


@pytest.fixture(scope="session")
def checkpointer(migrated_db: str) -> Iterator[object]:
    """One Postgres checkpointer (and connection pool) shared by every test app."""
    from backend.core.config import get_settings
    from backend.graph.checkpointer import create_postgres_checkpointer

    saver, pool = create_postgres_checkpointer(get_settings())
    yield saver
    pool.close()


def make_client(
    checkpointer: object, *, settings: object | None = None, transports: dict | None = None
) -> object:
    from fastapi.testclient import TestClient

    from backend.core.config import get_settings
    from backend.main import create_app
    from backend.services.analysis_runner import IncidentAnalysisRunner
    from backend.services.integrations import IntegrationFactory
    from database.session import get_session_factory

    cfg = settings or get_settings()
    runner = IncidentAnalysisRunner(
        get_session_factory(),
        cfg,
        checkpointer=checkpointer,  # type: ignore[arg-type]
        integrations=IntegrationFactory(cfg, transports=transports, sleep=lambda _: None),  # type: ignore[arg-type]
    )
    return TestClient(create_app(runner=runner))


@pytest.fixture
def app_client(clean_db: None, checkpointer: object) -> Iterator[object]:
    with make_client(checkpointer) as client:  # type: ignore[attr-defined]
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
