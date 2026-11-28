"""End-to-end API tests against a real PostgreSQL test database (no mocks)."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from database.models import AgentExecution, AuditLog, LogEntry, Tenant, UploadedFile, User
from database.session import get_session_factory
from tests.conftest import auth_headers

pytestmark = pytest.mark.db


def upload(client: TestClient, headers: dict[str, str], name: str, content: bytes) -> Any:
    return client.post(
        "/api/logs/upload", headers=headers, files=[("files", (name, content, "text/plain"))]
    )


def analyze_sample(client: TestClient, headers: dict[str, str], path: Path) -> dict[str, Any]:
    uploaded = upload(client, headers, path.name, path.read_bytes())
    assert uploaded.status_code == 201, uploaded.text
    file_id = uploaded.json()["data"][0]["id"]
    started = client.post("/api/incidents/analyze", headers=headers, json={"file_ids": [file_id]})
    assert started.status_code == 202, started.text
    incident_id = started.json()["data"]["incident_id"]
    # TestClient runs background tasks before returning, so the analysis has finished here.
    detail = client.get(f"/api/incidents/{incident_id}", headers=headers)
    assert detail.status_code == 200
    return detail.json()["data"]


def create_user(
    client: TestClient, headers: dict[str, str], email: str, role: str
) -> dict[str, str]:
    response = client.post(
        "/api/auth/users",
        headers=headers,
        json={"email": email, "password": "Sup3r-Secret-Pass", "role": role},
    )
    assert response.status_code == 201, response.text
    return auth_headers(client, email, "Sup3r-Secret-Pass")


# ---------------------------------------------------------------- health & auth
def test_health(app_client: TestClient) -> None:
    body = app_client.get("/api/health").json()
    assert body["success"] and body["data"]["checks"]["database"] == "ok"
    assert body["data"]["llm_enabled"] is False


def test_login_and_me(app_client: TestClient, admin_headers: dict[str, str]) -> None:
    me = app_client.get("/api/auth/me", headers=admin_headers).json()["data"]
    assert me["role"] == "admin" and me["email"] == "admin@opspilot.local"
    assert "password_hash" not in me


def test_bad_login_is_generic_and_audited(app_client: TestClient) -> None:
    for email in ("admin@opspilot.local", "nobody@example.com"):
        response = app_client.post(
            "/api/auth/login", json={"email": email, "password": "wrong-password"}
        )
        assert response.status_code == 401
        assert response.json()["error"]["message"] == "Invalid email or password"
    with get_session_factory()() as db:
        assert db.scalar(select(func.count()).where(AuditLog.action == "auth.login_failed")) == 2


def test_protected_endpoints_require_auth(app_client: TestClient) -> None:
    for method, path in [
        ("GET", "/api/incidents"),
        ("POST", "/api/logs/upload"),
        ("GET", "/api/dashboard/stats"),
    ]:
        response = app_client.request(method, path)
        assert response.status_code == 401
        assert response.json()["success"] is False
    assert (
        app_client.get("/api/incidents", headers={"Authorization": "Bearer garbage"}).status_code
        == 401
    )


def test_rbac_viewer_cannot_upload_or_create_users(
    app_client: TestClient, admin_headers: dict[str, str]
) -> None:
    viewer = create_user(app_client, admin_headers, "viewer@example.com", "viewer")
    assert upload(app_client, viewer, "a.log", b"ERROR x").status_code == 403
    response = app_client.post(
        "/api/auth/users",
        headers=viewer,
        json={"email": "x@example.com", "password": "Sup3r-Secret-Pass"},
    )
    assert response.status_code == 403
    assert app_client.get("/api/incidents", headers=viewer).status_code == 200


def test_duplicate_user_conflict(app_client: TestClient, admin_headers: dict[str, str]) -> None:
    create_user(app_client, admin_headers, "eng@example.com", "engineer")
    response = app_client.post(
        "/api/auth/users",
        headers=admin_headers,
        json={"email": "ENG@example.com", "password": "Sup3r-Secret-Pass"},
    )
    assert response.status_code == 409


# ---------------------------------------------------------------- upload validation
@pytest.mark.parametrize(
    ("name", "content", "status", "code"),
    [
        ("malware.exe", b"MZ...", 422, "validation_error"),
        ("empty.log", b"", 422, "validation_error"),
        ("bad.json", b"this is not json", 422, "validation_error"),
        ("bin.log", b"\x00\x01\x02\x03", 422, "validation_error"),
        ("one.csv", b"onlyonecolumn\nx\n", 422, "validation_error"),
    ],
)
def test_upload_rejects_invalid_files(
    app_client: TestClient,
    admin_headers: dict[str, str],
    name: str,
    content: bytes,
    status: int,
    code: str,
) -> None:
    response = upload(app_client, admin_headers, name, content)
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def test_upload_size_limit(app_client: TestClient, admin_headers: dict[str, str]) -> None:
    big = b"ERROR line\n" * (11 * 1024 * 1024 // 11 + 10)
    response = upload(app_client, admin_headers, "big.log", big)
    assert response.status_code == 413


def test_upload_redacts_secrets_before_storage(
    app_client: TestClient, admin_headers: dict[str, str]
) -> None:
    content = b"2026-11-27T10:00:00Z ERROR [api] auth failed password=SuperSecret99 key AKIAIOSFODNN7EXAMPLE\n"
    response = upload(app_client, admin_headers, "../../secret file.log", content)
    data = response.json()["data"][0]
    assert data["filename"] == "secret_file.log"
    assert data["redaction_count"] == 2
    with get_session_factory()() as db:
        stored = db.scalar(select(UploadedFile.content))
        assert stored is not None
        assert b"SuperSecret99" not in stored and b"AKIAIOSFODNN7EXAMPLE" not in stored


# ---------------------------------------------------------------- analysis workflow
def test_full_analysis_flow(
    app_client: TestClient, admin_headers: dict[str, str], samples_dir: Path
) -> None:
    detail = analyze_sample(app_client, admin_headers, samples_dir / "01_database_timeout.log")
    assert detail["status"] == "completed"
    assert detail["severity"] == "CRITICAL"
    assert detail["primary_category"] == "database_connection"
    assert "order-service" in detail["affected_services"]
    assert detail["issues"] and detail["issues"][0]["severity"] == "CRITICAL"
    assert detail["issues"][0]["sample_messages"]
    assert detail["duration_ms"] is not None
    assert detail["analysis"]["structured_logs"]["primary_category"] == "database_connection"
    assert "S3cr3tPassw0rd" not in json.dumps(detail)

    agents = app_client.get(f"/api/incidents/{detail['id']}/agents", headers=admin_headers).json()[
        "data"
    ]
    assert [a["agent_name"] for a in agents] == [
        "log_reader",
        "remediation",
        "cookbook",
        "jira",
        "notification",
    ]
    assert agents[0]["status"] == "succeeded"
    # No Slack/JIRA configured in tests: external agents are skipped with a reason, no approval asked.
    assert agents[3]["status"] == "skipped"
    assert "not configured" in agents[3]["output_summary"]["reason"]
    assert agents[0]["output_summary"]["severity"] == "CRITICAL"
    assert agents[0]["duration_ms"] is not None

    logs = app_client.get(
        f"/api/incidents/{detail['id']}/logs",
        headers=admin_headers,
        params={"level": ["ERROR"], "limit": 5},
    ).json()["data"]
    assert 0 < len(logs) <= 5 and all(e["level"] == "ERROR" for e in logs)
    with get_session_factory()() as db:
        assert (
            db.scalar(select(func.count()).select_from(LogEntry))
            == detail["parse_stats"]["parsed_entries"]
        )


def test_sse_stream_emits_update_and_complete(
    app_client: TestClient, admin_headers: dict[str, str], samples_dir: Path
) -> None:
    detail = analyze_sample(app_client, admin_headers, samples_dir / "05_k8s_pod_crash.log")
    with app_client.stream(
        "GET", f"/api/incidents/{detail['id']}/stream", headers=admin_headers
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = [
            line.split(":", 1)[1].strip()
            for line in response.iter_lines()
            if line.startswith("event:")
        ]
    assert events[0] == "update" and events[-1] == "complete"


def test_failed_analysis_is_recorded(app_client: TestClient, admin_headers: dict[str, str]) -> None:
    # Blank-ish content with no parsable entries makes the Log Reader raise AgentError.
    uploaded = upload(app_client, admin_headers, "blank.txt", b"\n \n\t\n").json()
    assert uploaded["success"] is False  # rejected at validation (empty)
    file_id = upload(app_client, admin_headers, "ok.txt", b"x").json()["data"][0]["id"]
    with get_session_factory()() as db, db.begin():
        stored = db.get(UploadedFile, uuid.UUID(file_id))
        assert stored is not None
        stored.content = b"   \n  \n"  # simulate content that parses to nothing
    started = app_client.post(
        "/api/incidents/analyze", headers=admin_headers, json={"file_ids": [file_id]}
    )
    detail = app_client.get(
        f"/api/incidents/{started.json()['data']['incident_id']}", headers=admin_headers
    ).json()["data"]
    assert detail["status"] == "failed"
    assert "No log entries" in detail["error"]
    assert detail["agents"][0]["status"] == "failed"


def test_analyze_unknown_file_is_404(app_client: TestClient, admin_headers: dict[str, str]) -> None:
    response = app_client.post(
        "/api/incidents/analyze",
        headers=admin_headers,
        json={"file_ids": ["00000000-0000-0000-0000-000000000000"]},
    )
    assert response.status_code == 404


def test_list_filters_dashboard_and_resolve(
    app_client: TestClient, admin_headers: dict[str, str], samples_dir: Path
) -> None:
    db_incident = analyze_sample(app_client, admin_headers, samples_dir / "01_database_timeout.log")
    analyze_sample(app_client, admin_headers, samples_dir / "03_memory_high.csv")
    analyze_sample(app_client, admin_headers, samples_dir / "06_network_connectivity.json")

    def listing(**params: Any) -> dict[str, Any]:
        return app_client.get("/api/incidents", headers=admin_headers, params=params).json()["data"]

    assert listing()["total"] == 3
    assert listing(severity="CRITICAL")["total"] == 1
    assert listing(severity=["HIGH", "CRITICAL"])["total"] == 3
    assert listing(service="search-indexer")["total"] == 1
    assert listing(q="memory")["total"] == 1
    assert listing(q="100%_")["total"] == 0  # LIKE wildcards are escaped
    assert listing(page=2, page_size=2)["items"].__len__() == 1
    assert listing(date_from="2000-01-01T00:00:00Z", date_to="2000-01-02T00:00:00Z")["total"] == 0
    assert (
        app_client.get(
            "/api/incidents", headers=admin_headers, params={"severity": "BOGUS"}
        ).status_code
        == 422
    )

    services = app_client.get("/api/incidents/services", headers=admin_headers).json()["data"]
    assert "order-service" in services

    resolved = app_client.post(f"/api/incidents/{db_incident['id']}/resolve", headers=admin_headers)
    assert resolved.json()["data"]["status"] == "resolved"
    assert (
        app_client.post(
            f"/api/incidents/{db_incident['id']}/resolve", headers=admin_headers
        ).status_code
        == 409
    )

    stats = app_client.get("/api/dashboard/stats", headers=admin_headers).json()["data"]
    assert stats["total_incidents"] == 3
    assert stats["by_severity"]["CRITICAL"] == 1 and stats["by_severity"]["HIGH"] == 2
    assert stats["resolved"] == 1 and stats["active_investigations"] == 0
    assert stats["avg_analysis_duration_ms"] is not None
    log_reader = next(a for a in stats["agent_stats"] if a["agent_name"] == "log_reader")
    assert log_reader["runs"] == 3 and log_reader["succeeded"] == 3
    assert {s["service"] for s in stats["top_services"]} >= {"order-service", "search-indexer"}
    assert sum(p["count"] for p in stats["trends"]) == 3


def test_tenant_isolation(
    app_client: TestClient, admin_headers: dict[str, str], samples_dir: Path
) -> None:
    from backend.core.security import hash_password

    detail = analyze_sample(app_client, admin_headers, samples_dir / "02_payment_http_500.json")
    with get_session_factory()() as db, db.begin():
        other = Tenant(name="Other", slug="other")
        db.add(other)
        db.flush()
        db.add(
            User(
                tenant_id=other.id,
                email="intruder@other.io",
                password_hash=hash_password("Intruder-Pass-1"),
                role="admin",
            )
        )
    intruder = auth_headers(app_client, "intruder@other.io", "Intruder-Pass-1")
    assert app_client.get(f"/api/incidents/{detail['id']}", headers=intruder).status_code == 404
    assert (
        app_client.get(f"/api/incidents/{detail['id']}/agents", headers=intruder).status_code == 404
    )
    assert (
        app_client.get(f"/api/incidents/{detail['id']}/stream", headers=intruder).status_code == 404
    )
    assert app_client.get("/api/incidents", headers=intruder).json()["data"]["total"] == 0
    # Another tenant's file IDs cannot be analysed either.
    file_id = detail["files"][0]["id"]
    response = app_client.post(
        "/api/incidents/analyze", headers=intruder, json={"file_ids": [file_id]}
    )
    assert response.status_code == 404


def test_execution_tracker_retries_retryable_errors(
    app_client: TestClient, admin_headers: dict[str, str]
) -> None:

    from pydantic import BaseModel

    from backend.agents.base import AgentError
    from backend.schemas.common import AgentName
    from backend.services.execution_tracker import ExecutionTracker
    from database.models import Incident

    class In(BaseModel):
        x: int

    class Out(BaseModel):
        y: int

    class Flaky:
        name = AgentName.LOG_READER

        def __init__(self, failures: int, retryable: bool) -> None:
            self.failures, self.retryable = failures, retryable

        def run(self, data: In) -> Out:
            if self.failures:
                self.failures -= 1
                raise AgentError("transient", retryable=self.retryable)
            return Out(y=data.x * 2)

        def summarize_input(self, data: In) -> dict[str, object]:
            return {"x": data.x}

        def summarize_output(self, result: Out) -> dict[str, object]:
            return {"y": result.y}

    factory = get_session_factory()
    with factory() as db, db.begin():
        tenant = db.scalar(select(Tenant))
        assert tenant is not None
        incident = Incident(tenant_id=tenant.id, title="tracker test", status="running")
        db.add(incident)
        db.flush()
        incident_id: uuid.UUID = incident.id

    tracker = ExecutionTracker(factory, max_attempts=3, sleep=lambda _: None)
    assert tracker.run(incident_id, Flaky(2, True), In(x=21)).y == 42
    with pytest.raises(AgentError):
        tracker.run(incident_id, Flaky(1, False), In(x=1))
    with factory() as db:
        rows = db.scalars(
            select(AgentExecution)
            .where(AgentExecution.incident_id == incident_id)
            .order_by(AgentExecution.created_at)
        ).all()
        assert [(r.status, r.retry_count) for r in rows] == [("succeeded", 2), ("failed", 0)]
        assert rows[0].output_summary == {"y": 42}
