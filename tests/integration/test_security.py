"""Security regression suite: authn/authz coverage of every route, headers, CORS, input fuzzing."""

from __future__ import annotations

import os
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from database.models import User
from database.session import get_session_factory
from tests.conftest import auth_headers

pytestmark = pytest.mark.db

PUBLIC = {("GET", "/api/health"), ("POST", "/api/auth/login")}
DUMMY = {"incident_id": str(uuid.uuid4()), "document_id": str(uuid.uuid4()), "provider": "slack"}


def api_routes(client: TestClient) -> list[tuple[str, str]]:
    """Every operation in the OpenAPI schema (version-proof route enumeration)."""
    schema = client.get("/openapi.json").json()
    routes = []
    for template, operations in schema["paths"].items():
        if not template.startswith("/api/"):
            continue
        for method in operations:
            if (method.upper(), template) not in PUBLIC:
                routes.append((method.upper(), template.format(**DUMMY)))
    return routes


def test_every_api_route_requires_authentication(app_client: TestClient) -> None:
    routes = api_routes(app_client)
    assert len(routes) >= 20  # sanity: the enumeration really found the API
    for method, path in routes:
        for headers in ({}, {"Authorization": "Bearer not-a-jwt"}, {"Authorization": "Basic YTpi"}):
            response = app_client.request(method, path, headers=headers)
            assert (
                response.status_code == 401
            ), f"{method} {path} with {headers} -> {response.status_code}"


MUTATIONS_FORBIDDEN_FOR_VIEWER = [
    ("POST", "/api/logs/upload"),
    ("POST", "/api/incidents/analyze"),
    ("POST", "/api/incidents/{incident_id}/approve"),
    ("POST", "/api/incidents/{incident_id}/reject"),
    ("POST", "/api/incidents/{incident_id}/resolve"),
    ("POST", "/api/knowledge/upload"),
    ("DELETE", "/api/knowledge/{document_id}"),
    ("POST", "/api/knowledge/{document_id}/reindex"),
    ("GET", "/api/integrations"),
    ("POST", "/api/integrations/slack"),
    ("POST", "/api/integrations/jira"),
    ("POST", "/api/integrations/{provider}/test"),
    ("POST", "/api/auth/users"),
]


@pytest.mark.parametrize(("method", "path"), MUTATIONS_FORBIDDEN_FOR_VIEWER)
def test_viewer_cannot_mutate(
    app_client: TestClient, admin_headers: dict[str, str], method: str, path: str
) -> None:
    app_client.post("/api/auth/users", headers=admin_headers,
                    json={"email": "ro@acme.io", "password": "Viewer-Pass-123", "role": "viewer"})  # fmt: skip
    viewer = auth_headers(app_client, "ro@acme.io", "Viewer-Pass-123")
    response = app_client.request(method, path.format(**DUMMY), headers=viewer)
    assert response.status_code == 403, f"{method} {path} -> {response.status_code}"


def test_engineer_cannot_manage_integrations_or_users(
    app_client: TestClient, admin_headers: dict[str, str]
) -> None:
    app_client.post("/api/auth/users", headers=admin_headers,
                    json={"email": "eng@acme.io", "password": "Engineer-Pass-1", "role": "engineer"})  # fmt: skip
    eng = auth_headers(app_client, "eng@acme.io", "Engineer-Pass-1")
    assert app_client.get("/api/integrations", headers=eng).status_code == 403
    assert (
        app_client.post(
            "/api/integrations/slack", headers=eng, json={"channel_id": "C0123456"}
        ).status_code
        == 403
    )
    assert app_client.post("/api/auth/users", headers=eng,
                           json={"email": "x@acme.io", "password": "Whatever-Pass-1"}).status_code == 403  # fmt: skip


def test_deactivated_user_token_is_rejected(
    app_client: TestClient, admin_headers: dict[str, str]
) -> None:
    app_client.post("/api/auth/users", headers=admin_headers,
                    json={"email": "gone@acme.io", "password": "Gone-Pass-123", "role": "engineer"})  # fmt: skip
    token = auth_headers(app_client, "gone@acme.io", "Gone-Pass-123")
    with get_session_factory()() as db, db.begin():
        db.execute(update(User).where(User.email == "gone@acme.io").values(is_active=False))
    assert app_client.get("/api/auth/me", headers=token).status_code == 401
    assert (
        app_client.post(
            "/api/auth/login", json={"email": "gone@acme.io", "password": "Gone-Pass-123"}
        ).status_code
        == 401
    )


def test_security_headers(app_client: TestClient, admin_headers: dict[str, str]) -> None:
    response = app_client.get("/api/incidents", headers=admin_headers)
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Request-ID"]
    assert "Strict-Transport-Security" not in response.headers  # only in production


def test_cors_only_allows_configured_origin(app_client: TestClient) -> None:
    allowed = app_client.options("/api/incidents", headers={
        "Origin": "http://localhost:8501", "Access-Control-Request-Method": "GET"})  # fmt: skip
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:8501"
    evil = app_client.options("/api/incidents", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})  # fmt: skip
    assert "access-control-allow-origin" not in evil.headers


def test_errors_do_not_leak_internals(
    app_client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = app_client.get("/api/incidents/not-a-uuid", headers=admin_headers)
    assert response.status_code == 422
    assert "Traceback" not in response.text and "sqlalchemy" not in response.text.lower()


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("nested.json", b"[" * 100_000 + b"]" * 100_000),  # recursion bomb
        ("nested.log", b"{" * 50_000),
        ("random.log", os.urandom(4096).replace(b"\x00", b"\x01")),
        ("longline.log", b"ERROR " + b"A" * 2_000_000),
        ("unicode.txt", "ERROR ‮ ﻿ 💥 ‮ svc=api failure\n".encode() * 100),
        ("weird.csv", b'a,b\n"unterminated,1\n'),
    ],
)
def test_upload_fuzzing_never_500s(app_client: TestClient, admin_headers: dict[str, str], name: str,
                                   content: bytes) -> None:  # fmt: skip
    response = app_client.post("/api/logs/upload", headers=admin_headers,
                                files=[("files", (name, content, "text/plain"))])  # fmt: skip
    assert response.status_code in (201, 413, 422), response.text[:300]
    if response.status_code == 201:
        fid = response.json()["data"][0]["id"]
        started = app_client.post(
            "/api/incidents/analyze", headers=admin_headers, json={"file_ids": [fid]}
        )
        assert started.status_code == 202
        detail = app_client.get(
            f"/api/incidents/{started.json()['data']['incident_id']}", headers=admin_headers
        )
        assert detail.json()["data"]["status"] in ("completed", "failed")


def test_sql_and_like_injection_in_search(
    app_client: TestClient, admin_headers: dict[str, str]
) -> None:
    for q in ("' OR 1=1 --", "%", "_", "\\", "'; DROP TABLE incidents; --"):
        response = app_client.get("/api/incidents", headers=admin_headers, params={"q": q})
        assert response.status_code == 200 and response.json()["data"]["total"] == 0
    assert app_client.get("/api/health").json()["data"]["checks"]["database"] == "ok"
