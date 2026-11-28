"""Multi-agent LangGraph workflow end to end: approval gate, JIRA, Slack, RAG, dedup, resume.

Slack/JIRA are real HTTP clients talking to httpx.MockTransport endpoints (mocked integrations are
used in automated tests only)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.core.config import Settings, get_settings
from database.models import AuditLog, JiraTicket, SlackNotification
from database.session import get_session_factory
from tests.conftest import auth_headers, make_client

pytestmark = pytest.mark.db


class FakeJira:
    def __init__(self, status: int = 201) -> None:
        self.created: list[dict[str, Any]] = []
        self.status = status

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rest/api/3/issue":
            if self.status != 201:
                return httpx.Response(self.status, json={"errorMessages": ["nope"]})
            self.created.append(json.loads(request.content)["fields"])
            return httpx.Response(201, json={"id": "1", "key": f"OPS-{len(self.created)}"})
        if request.url.path == "/rest/api/3/myself":
            return httpx.Response(200, json={"displayName": "Ops Bot"})
        if request.url.path.startswith("/rest/api/3/project/"):
            return httpx.Response(
                200, json={"name": "Operations", "issueTypes": [{"name": "Task"}]}
            )
        return httpx.Response(404)


class FakeSlack:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        if request.url.path.endswith("chat.postMessage"):
            self.messages.append(body)
            return httpx.Response(
                200,
                json={"ok": True, "ts": f"1700.{len(self.messages)}", "channel": body["channel"]},
            )
        if request.url.path.endswith("auth.test"):
            return httpx.Response(200, json={"ok": True, "team": "Acme", "user": "opspilot"})
        return httpx.Response(200, json={"ok": False, "error": "unknown_method"})


def configured_settings(**overrides: Any) -> Settings:
    values = get_settings().model_dump()
    values.update(
        slack_bot_token="xoxb-test-token-123456",
        slack_channel_id="C0123456",
        jira_base_url="https://acme.atlassian.net",
        jira_email="bot@acme.io",
        jira_api_token="jira-token",
        jira_project_key="OPS",
        **overrides,
    )
    return Settings(**values)


@pytest.fixture
def fakes() -> tuple[FakeJira, FakeSlack]:
    return FakeJira(), FakeSlack()


@pytest.fixture
def wired(
    clean_db: None, checkpointer: object, fakes: tuple[FakeJira, FakeSlack]
) -> Iterator[TestClient]:
    jira, slack = fakes
    transports = {"jira": httpx.MockTransport(jira), "slack": httpx.MockTransport(slack)}
    with make_client(checkpointer, settings=configured_settings(), transports=transports) as client:  # type: ignore[attr-defined]
        yield client


def start(client: TestClient, headers: dict[str, str], sample: Path) -> dict[str, Any]:
    fid = client.post(
        "/api/logs/upload",
        headers=headers,
        files=[("files", (sample.name, sample.read_bytes(), "text/plain"))],
    ).json()["data"][0]["id"]
    iid = client.post("/api/incidents/analyze", headers=headers, json={"file_ids": [fid]}).json()[
        "data"
    ]["incident_id"]
    return client.get(f"/api/incidents/{iid}", headers=headers).json()["data"]


def detail(client: TestClient, headers: dict[str, str], iid: str) -> dict[str, Any]:
    return client.get(f"/api/incidents/{iid}", headers=headers).json()["data"]


def test_critical_incident_pauses_for_approval_then_creates_ticket_and_notifies(
    wired: TestClient, fakes: tuple[FakeJira, FakeSlack], samples_dir: Path
) -> None:
    jira, slack = fakes
    h = auth_headers(wired)
    d = start(wired, h, samples_dir / "01_database_timeout.log")

    # Paused at the human-in-the-loop gate: analysis done, nothing sent yet.
    assert d["status"] == "awaiting_approval" and d["approval_status"] == "pending"
    assert (
        d["approvals"][0]["status"] == "pending"
        and d["approvals"][0]["action_type"] == "jira+slack"
    )
    rem, cb = d["analysis"]["remediation"], d["analysis"]["cookbook"]
    assert (
        rem["method"] == "rule" and rem["root_cause"]["confirmed_facts"] and rem["recommendations"]
    )
    assert cb["steps"] and cb["markdown"].startswith("# Runbook")
    assert d["analysis"]["actions"]["jira"]["run"] and d["analysis"]["actions"]["slack"]["run"]
    assert not jira.created and not slack.messages
    with wired.stream("GET", f"/api/incidents/{d['id']}/stream", headers=h) as r:
        events = [ln.split(":", 1)[1].strip() for ln in r.iter_lines() if ln.startswith("event:")]
    assert events[-1] == "awaiting_approval"

    approved = wired.post(f"/api/incidents/{d['id']}/approve", headers=h, json={"comment": "go"})
    assert approved.status_code == 200 and approved.json()["data"]["status"] == "approved"

    d = detail(wired, h, d["id"])
    assert d["status"] == "completed" and d["approval_status"] == "approved"
    assert [(a["agent_name"], a["status"]) for a in d["agents"]] == [
        ("log_reader", "succeeded"),
        ("remediation", "succeeded"),
        ("cookbook", "succeeded"),
        ("jira", "succeeded"),
        ("notification", "succeeded"),
    ]
    assert len(jira.created) == 1 and jira.created[0]["priority"] == {"name": "Highest"}
    assert d["analysis"]["jira_ticket"]["issue_key"] == "OPS-1"
    assert len(slack.messages) == 1 and "OPS-1" in json.dumps(slack.messages[0]["blocks"])
    assert d["analysis"]["slack_notification"]["message_ts"] == "1700.1"
    with get_session_factory()() as db:
        assert db.scalar(select(JiraTicket.status)) == "created"
        assert db.scalar(select(SlackNotification.status)) == "sent"
        assert (
            db.scalar(select(AuditLog.id).where(AuditLog.action == "incident.approved")) is not None
        )

    # A decision can only be made once.
    assert wired.post(f"/api/incidents/{d['id']}/approve", headers=h).status_code == 409


def test_rejection_skips_external_actions(
    wired: TestClient, fakes: tuple[FakeJira, FakeSlack], samples_dir: Path
) -> None:
    jira, slack = fakes
    h = auth_headers(wired)
    d = start(wired, h, samples_dir / "05_k8s_pod_crash.log")
    assert d["status"] == "awaiting_approval"
    assert (
        wired.post(
            f"/api/incidents/{d['id']}/reject", headers=h, json={"comment": "false alarm"}
        ).status_code
        == 200
    )
    d = detail(wired, h, d["id"])
    assert d["status"] == "completed" and d["approval_status"] == "rejected"
    statuses = {
        a["agent_name"]: (a["status"], a["output_summary"].get("reason")) for a in d["agents"]
    }
    assert statuses["jira"] == ("skipped", "rejected by approver")
    assert statuses["notification"] == ("skipped", "rejected by approver")
    assert not jira.created and not slack.messages


def test_duplicate_incidents_reuse_ticket_and_notification(
    wired: TestClient, fakes: tuple[FakeJira, FakeSlack], samples_dir: Path
) -> None:
    jira, slack = fakes
    h = auth_headers(wired)
    for _ in range(2):
        d = start(wired, h, samples_dir / "02_payment_http_500.json")
        wired.post(f"/api/incidents/{d['id']}/approve", headers=h)
    second = detail(wired, h, d["id"])
    assert len(jira.created) == 1 and len(slack.messages) == 1
    assert second["analysis"]["jira_ticket"]["deduplicated"] is True
    assert second["analysis"]["jira_ticket"]["issue_key"] == "OPS-1"
    assert second["analysis"]["slack_notification"]["deduplicated"] is True


def test_viewer_cannot_approve(wired: TestClient, samples_dir: Path) -> None:
    h = auth_headers(wired)
    wired.post(
        "/api/auth/users",
        headers=h,
        json={"email": "v@acme.io", "password": "Viewer-Pass-123", "role": "viewer"},
    )
    d = start(wired, h, samples_dir / "01_database_timeout.log")
    viewer = auth_headers(wired, "v@acme.io", "Viewer-Pass-123")
    assert wired.post(f"/api/incidents/{d['id']}/approve", headers=viewer).status_code == 403
    assert detail(wired, h, d["id"])["status"] == "awaiting_approval"


def test_jira_failure_is_recorded_and_slack_still_sent(
    clean_db: None, checkpointer: object, samples_dir: Path
) -> None:
    jira, slack = FakeJira(status=401), FakeSlack()
    transports = {"jira": httpx.MockTransport(jira), "slack": httpx.MockTransport(slack)}
    with make_client(checkpointer, settings=configured_settings(), transports=transports) as client:  # type: ignore[attr-defined]
        h = auth_headers(client)
        d = start(client, h, samples_dir / "01_database_timeout.log")
        client.post(f"/api/incidents/{d['id']}/approve", headers=h)
        d = detail(client, h, d["id"])
    assert d["status"] == "completed"
    assert "credentials" in d["analysis"]["jira_ticket"]["error"]
    assert any("JIRA ticket failed" in e for e in d["analysis"]["errors"])
    assert len(slack.messages) == 1 and "not created" in json.dumps(slack.messages[0]["blocks"])
    assert {a["agent_name"]: a["status"] for a in d["agents"]}["jira"] == "failed"


def test_high_severity_respects_jira_threshold_and_auto_approval(
    clean_db: None, checkpointer: object, samples_dir: Path
) -> None:
    jira, slack = FakeJira(), FakeSlack()
    cfg = configured_settings(jira_create_for_high=False, require_approval=False)
    transports = {"jira": httpx.MockTransport(jira), "slack": httpx.MockTransport(slack)}
    with make_client(checkpointer, settings=cfg, transports=transports) as client:  # type: ignore[attr-defined]
        h = auth_headers(client)
        d = start(client, h, samples_dir / "03_memory_high.csv")  # HIGH
    assert d["status"] == "completed" and d["severity"] == "HIGH"
    assert not jira.created and len(slack.messages) == 1
    assert "below threshold" in d["analysis"]["actions"]["jira"]["reason"]
    assert d["approvals"][0]["comment"].startswith("auto-approved")


def test_workflow_resumes_from_checkpoint_in_a_new_process(
    clean_db: None, checkpointer: object, samples_dir: Path
) -> None:
    """Pause in one app instance, approve in a brand-new one (new graph, same Postgres checkpoint)."""
    jira, slack = FakeJira(), FakeSlack()
    transports = {"jira": httpx.MockTransport(jira), "slack": httpx.MockTransport(slack)}
    with make_client(checkpointer, settings=configured_settings(), transports=transports) as first:  # type: ignore[attr-defined]
        h = auth_headers(first)
        d = start(first, h, samples_dir / "01_database_timeout.log")
        assert d["status"] == "awaiting_approval"
    with make_client(checkpointer, settings=configured_settings(), transports=transports) as second:  # type: ignore[attr-defined]
        h = auth_headers(second)
        second.post(f"/api/incidents/{d['id']}/approve", headers=h)
        d = detail(second, h, d["id"])
    assert d["status"] == "completed" and len(jira.created) == 1
    # log_reader ran exactly once: the new process resumed, it did not restart the analysis
    assert [a["agent_name"] for a in d["agents"]].count("log_reader") == 1


def test_rag_context_is_cited_by_remediation(wired: TestClient, samples_dir: Path) -> None:
    h = auth_headers(wired)
    kb = samples_dir.parent / "knowledge"
    for path in sorted(kb.glob("*.md")):
        kind = "incident_report" if "postmortem" in path.name else "runbook"
        r = wired.post(
            "/api/knowledge/upload",
            headers=h,
            files={"file": (path.name, path.read_bytes())},
            data={"doc_type": kind},
        )
        assert r.status_code == 201, r.text
    d = start(wired, h, samples_dir / "02_payment_http_500.json")
    rem = d["analysis"]["remediation"]
    titles = {s["title"] for r in rem["recommendations"] for s in r["sources"]}
    assert any("cardpay" in t.lower() for t in titles)
    assert any("cardpay" in r["title"].lower() for r in rem["related_incidents"])
    assert d["analysis"]["retrieved_context"]
