"""Persistence used by workflow nodes. Each method is its own short transaction so progress is
visible to the API/SSE stream while the workflow is still running."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session, sessionmaker

from backend.schemas.agents import (
    CookbookOutput,
    JiraTicketOutput,
    LogFileInput,
    LogReaderInput,
    LogReaderOutput,
    NotificationOutput,
    RemediationOutput,
)
from backend.schemas.common import ApprovalStatus, IncidentStatus
from database.models import (
    AgentExecution,
    Approval,
    ClassifiedIssue,
    Incident,
    JiraTicket,
    LogEntry,
    RemediationAction,
    SlackNotification,
)

_INSERT_BATCH = 2000


class IncidentStore:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self.session_factory = session_factory

    # ------------------------------------------------------------------ lifecycle
    def start(self, incident_id: uuid.UUID) -> tuple[uuid.UUID, str, LogReaderInput]:
        with self.session_factory() as db, db.begin():
            incident = db.get(Incident, incident_id)
            if incident is None:
                raise LookupError(f"Incident {incident_id} not found")
            incident.status = IncidentStatus.RUNNING.value
            incident.started_at = incident.started_at or datetime.now(UTC)
            files = [
                LogFileInput(
                    file_id=str(f.id),
                    filename=f.filename,
                    file_format=f.file_format,  # type: ignore[arg-type,unused-ignore]
                    content=f.content.decode("utf-8"),
                )
                for f in incident.files
            ]
            return incident.tenant_id, incident.title, LogReaderInput(files=files)

    def set_status(self, incident_id: uuid.UUID, status: IncidentStatus, **fields: Any) -> None:
        with self.session_factory() as db, db.begin():
            incident = db.get(Incident, incident_id)
            if incident:
                incident.status = status.value
                for key, value in fields.items():
                    setattr(incident, key, value)

    def merge_analysis(self, incident_id: uuid.UUID, **parts: Any) -> None:
        with self.session_factory() as db, db.begin():
            incident = db.get(Incident, incident_id)
            if incident:
                incident.analysis = {**(incident.analysis or {}), **parts}

    def mark_failed(self, incident_id: uuid.UUID, error: str) -> None:
        with self.session_factory() as db, db.begin():
            incident = db.get(Incident, incident_id)
            if incident:
                incident.status = IncidentStatus.FAILED.value
                incident.error = error[:4000]
                incident.completed_at = datetime.now(UTC)
                if incident.started_at:
                    incident.duration_ms = int(
                        (datetime.now(UTC) - incident.started_at).total_seconds() * 1000
                    )

    # ------------------------------------------------------------------ agent results
    def save_log_reader(
        self, incident_id: uuid.UUID, data: LogReaderInput, result: LogReaderOutput
    ) -> None:
        file_ids = {f.filename: uuid.UUID(f.file_id) for f in data.files}
        rows = [
            {
                "id": uuid.uuid4(),
                "incident_id": incident_id,
                "uploaded_file_id": file_ids.get(e.source_file or ""),
                "line_number": e.line_number,
                "timestamp": e.timestamp,
                "level": e.level.value,
                "service": e.service[:120] if e.service else None,
                "message": e.message[:20000],
                "raw": e.raw[:20000],
                "error_code": e.error_code,
                "trace_id": e.trace_id,
                "source_file": e.source_file,
                "attributes": e.attributes,
            }
            for e in result.entries
        ]
        with self.session_factory() as db, db.begin():
            # Idempotent: a resumed/retried node must not duplicate rows.
            db.execute(delete(LogEntry).where(LogEntry.incident_id == incident_id))
            db.execute(delete(ClassifiedIssue).where(ClassifiedIssue.incident_id == incident_id))
            for i in range(0, len(rows), _INSERT_BATCH):
                db.execute(insert(LogEntry), rows[i : i + _INSERT_BATCH])
            for issue in result.issues:
                db.add(
                    ClassifiedIssue(
                        incident_id=incident_id,
                        signature=issue.signature,
                        category=issue.category.value,
                        severity=issue.severity.value,
                        level=issue.level.value,
                        service=issue.service,
                        error_code=issue.error_code,
                        count=issue.count,
                        first_seen=issue.first_seen,
                        last_seen=issue.last_seen,
                        is_recurring=issue.is_recurring,
                        sample_messages=issue.sample_messages,
                        trace_ids=issue.trace_ids,
                        line_numbers=issue.line_numbers,
                        classification_source=issue.classification_source,
                        rationale=issue.rationale,
                    )
                )
            incident = db.get(Incident, incident_id)
            assert incident is not None
            incident.severity = result.severity.value
            incident.primary_category = result.primary_category.value
            incident.affected_services = result.services[:20]
            incident.error_summary = result.summary
            incident.level_counts = {k.value: v for k, v in result.level_counts.items()}
            incident.parse_stats = result.parse_stats.model_dump()
            incident.analysis = {
                **(incident.analysis or {}),
                "structured_logs": result.model_dump(mode="json", exclude={"entries"}),
            }

    def save_remediation(self, incident_id: uuid.UUID, result: RemediationOutput) -> None:
        with self.session_factory() as db, db.begin():
            db.execute(
                delete(RemediationAction).where(RemediationAction.incident_id == incident_id)
            )
            for order, rec in enumerate(result.recommendations):
                db.add(
                    RemediationAction(
                        incident_id=incident_id,
                        order_index=order,
                        title=rec.title[:300],
                        description=rec.description,
                        rationale=rec.rationale,
                        confidence=rec.confidence,
                        is_hypothesis=rec.is_hypothesis,
                        risk_level=rec.risk_level,
                        evidence=[e.model_dump() for e in rec.evidence],
                        sources=[s.model_dump() for s in rec.sources],
                    )
                )
            incident = db.get(Incident, incident_id)
            assert incident is not None
            incident.root_cause = result.root_cause.model_dump(mode="json")
            incident.analysis = {
                **(incident.analysis or {}),
                "remediation": result.model_dump(mode="json"),
            }

    def save_cookbook(self, incident_id: uuid.UUID, result: CookbookOutput) -> None:
        self.merge_analysis(incident_id, cookbook=result.model_dump(mode="json"))

    # ------------------------------------------------------------------ approvals
    def approval_pending_or_create(self, incident_id: uuid.UUID, action_type: str) -> Approval:
        """Idempotent: returns the existing approval (possibly already decided) or creates one."""
        with self.session_factory() as db, db.begin():
            approval = db.scalar(
                select(Approval)
                .where(Approval.incident_id == incident_id)
                .order_by(Approval.created_at.desc())
            )
            if approval is None:
                approval = Approval(
                    incident_id=incident_id,
                    action_type=action_type,
                    status=ApprovalStatus.PENDING.value,
                )
                db.add(approval)
                incident = db.get(Incident, incident_id)
                assert incident is not None
                incident.status = IncidentStatus.AWAITING_APPROVAL.value
                incident.approval_status = ApprovalStatus.PENDING.value
                db.flush()
            db.expunge(approval)
            return approval

    def auto_approve(self, incident_id: uuid.UUID, action_type: str) -> None:
        with self.session_factory() as db, db.begin():
            db.add(
                Approval(
                    incident_id=incident_id,
                    action_type=action_type,
                    status=ApprovalStatus.APPROVED.value,
                    decided_at=datetime.now(UTC),
                    comment="auto-approved (REQUIRE_APPROVAL=false)",
                )
            )
            incident = db.get(Incident, incident_id)
            if incident:
                incident.approval_status = ApprovalStatus.APPROVED.value

    # ------------------------------------------------------------------ JIRA / Slack dedup + records
    def find_ticket(
        self, incident_id: uuid.UUID, tenant_id: uuid.UUID, fingerprint: str, hours: int
    ) -> tuple[str, str] | None:
        since = datetime.now(UTC) - timedelta(hours=hours)
        with self.session_factory() as db:
            row = db.execute(
                select(JiraTicket.issue_key, JiraTicket.issue_url)
                .join(Incident, Incident.id == JiraTicket.incident_id)
                .where(
                    Incident.tenant_id == tenant_id,
                    JiraTicket.status == "created",
                    (JiraTicket.incident_id == incident_id)
                    | ((JiraTicket.fingerprint == fingerprint) & (JiraTicket.created_at >= since)),
                )
                .order_by(JiraTicket.created_at.desc())
                .limit(1)
            ).first()
            return (row[0], row[1]) if row and row[0] and row[1] else None

    def save_ticket(
        self,
        incident_id: uuid.UUID,
        fingerprint: str,
        out: JiraTicketOutput | None,
        error: str | None = None,
    ) -> None:
        with self.session_factory() as db, db.begin():
            key = f"jira:{incident_id}"
            row = db.scalar(select(JiraTicket).where(JiraTicket.dedup_key == key))
            if row is None:
                row = JiraTicket(incident_id=incident_id, dedup_key=key, summary="")
                db.add(row)
            row.fingerprint = fingerprint
            row.attempts = (row.attempts or 0) + (out.attempts if out else 1)
            if out:
                row.issue_key, row.issue_url, row.priority = (
                    out.issue_key,
                    out.issue_url,
                    out.priority,
                )
                row.summary = (out.summary or row.summary or out.issue_key or "")[:300]
                row.status = "deduplicated" if out.deduplicated else "created"
                row.is_demo = out.demo
                row.request_payload = out.request_payload
                row.error = None
            else:
                row.status, row.error = "failed", error

    def find_notification(
        self, incident_id: uuid.UUID, tenant_id: uuid.UUID, fingerprint: str, minutes: int
    ) -> str | None:
        since = datetime.now(UTC) - timedelta(minutes=minutes)
        with self.session_factory() as db:
            return db.scalar(
                select(SlackNotification.message_ts)
                .join(Incident, Incident.id == SlackNotification.incident_id)
                .where(
                    Incident.tenant_id == tenant_id,
                    SlackNotification.status == "sent",
                    (SlackNotification.incident_id == incident_id)
                    | (
                        (SlackNotification.fingerprint == fingerprint)
                        & (SlackNotification.created_at >= since)
                    ),
                )
                .order_by(SlackNotification.created_at.desc())
                .limit(1)
            )

    def save_notification(
        self,
        incident_id: uuid.UUID,
        fingerprint: str,
        out: NotificationOutput | None,
        error: str | None = None,
    ) -> None:
        with self.session_factory() as db, db.begin():
            key = f"slack:{incident_id}"
            row = db.scalar(select(SlackNotification).where(SlackNotification.dedup_key == key))
            if row is None:
                row = SlackNotification(incident_id=incident_id, dedup_key=key)
                db.add(row)
            row.fingerprint = fingerprint
            row.attempts = (row.attempts or 0) + (out.attempts if out else 1)
            if out:
                row.channel_id, row.message_ts, row.is_demo = (
                    out.channel_id,
                    out.message_ts,
                    out.demo,
                )
                row.status = "deduplicated" if out.deduplicated else "sent"
                row.payload, row.error = out.payload, None
            else:
                row.status, row.error = "failed", error

    # ------------------------------------------------------------------ finalize
    def finalize(
        self, incident_id: uuid.UUID, state: dict[str, Any], started: float | None = None
    ) -> None:
        with self.session_factory() as db, db.begin():
            incident = db.get(Incident, incident_id)
            assert incident is not None
            tokens, cost = db.execute(
                select(
                    func.coalesce(
                        func.sum(AgentExecution.prompt_tokens + AgentExecution.completion_tokens), 0
                    ),
                    func.coalesce(func.sum(AgentExecution.cost_usd), 0.0),
                ).where(AgentExecution.incident_id == incident_id)
            ).one()
            incident.analysis = {
                **(incident.analysis or {}),
                "actions": state.get("actions", {}),
                "jira_ticket": state.get("jira_ticket"),
                "slack_notification": state.get("slack_notification"),
                "approval_status": state.get("approval_status", ApprovalStatus.NOT_REQUIRED.value),
                "errors": state.get("errors", []),
                "execution_status": IncidentStatus.COMPLETED.value,
            }
            incident.approval_status = state.get("approval_status", incident.approval_status)
            incident.total_tokens = int(tokens)
            incident.total_cost_usd = round(float(cost), 6)
            incident.status = IncidentStatus.COMPLETED.value
            incident.completed_at = datetime.now(UTC)
            if incident.started_at:
                # Wall-clock time spent analysing, excluding time spent waiting for a human.
                waited: Any = db.scalar(
                    select(func.max(Approval.decided_at) - func.min(Approval.requested_at)).where(
                        Approval.incident_id == incident_id, Approval.decided_by.is_not(None)
                    )
                )
                waited_s = waited.total_seconds() if isinstance(waited, timedelta) else 0.0
                total_s = (incident.completed_at - incident.started_at).total_seconds()
                incident.duration_ms = int(max(0.0, total_s - waited_s) * 1000)
            elif started is not None:
                incident.duration_ms = int((time.monotonic() - started) * 1000)
