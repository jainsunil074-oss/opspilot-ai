"""Background incident analysis.

Milestone 1: runs the Log Reader Agent and persists results using the IncidentState shape.
Milestone 2 replaces the body of `IncidentAnalysisRunner.run` with the LangGraph workflow.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import insert, update
from sqlalchemy.orm import Session, sessionmaker

from backend.agents.log_reader import LangChainSemanticClassifier, LogReaderAgent
from backend.core.config import Settings
from backend.core.llm import get_chat_model
from backend.core.logging import get_logger, incident_id_ctx
from backend.schemas.agents import LogFileInput, LogReaderInput, LogReaderOutput
from backend.schemas.common import IncidentStatus
from backend.services.execution_tracker import ExecutionTracker
from backend.tools.log_classifier import SeverityClassifier
from backend.tools.log_parser import LogParser
from database.models import ClassifiedIssue, Incident, LogEntry

logger = get_logger(__name__)
_INSERT_BATCH = 2000


def build_log_reader(settings: Settings) -> LogReaderAgent:
    chat_model = get_chat_model(settings)
    semantic = LangChainSemanticClassifier(chat_model, settings.llm_model) if chat_model else None
    return LogReaderAgent(
        parser=LogParser(max_entries=settings.max_log_lines),
        classifier=SeverityClassifier(settings.critical_services, settings.recurring_threshold),
        semantic=semantic,
    )


class IncidentAnalysisRunner:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        settings: Settings,
        log_reader: LogReaderAgent | None = None,
        tracker: ExecutionTracker | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.log_reader = log_reader or build_log_reader(settings)
        self.tracker = tracker or ExecutionTracker(session_factory)

    def run(self, incident_id: uuid.UUID) -> None:
        token = incident_id_ctx.set(str(incident_id))
        started = time.monotonic()
        try:
            data = self._mark_running_and_load(incident_id)
            result = self.tracker.run(incident_id, self.log_reader, data)
            self._persist(incident_id, data, result, started)
            logger.info("incident_analysis_completed", extra={"severity": result.severity.value})
        except Exception as exc:
            logger.exception("incident_analysis_failed")
            self._mark_failed(incident_id, f"{type(exc).__name__}: {exc}", started)
        finally:
            incident_id_ctx.reset(token)

    # ------------------------------------------------------------------ steps
    def _mark_running_and_load(self, incident_id: uuid.UUID) -> LogReaderInput:
        with self.session_factory() as db, db.begin():
            incident = db.get(Incident, incident_id)
            if incident is None:
                raise LookupError(f"Incident {incident_id} not found")
            incident.status = IncidentStatus.RUNNING.value
            incident.started_at = datetime.now(UTC)
            files = [
                LogFileInput(
                    file_id=str(f.id),
                    filename=f.filename,
                    file_format=f.file_format,  # validated on upload
                    content=f.content.decode("utf-8"),
                )
                for f in incident.files
            ]
        return LogReaderInput(files=files)

    def _persist(
        self, incident_id: uuid.UUID, data: LogReaderInput, result: LogReaderOutput, started: float
    ) -> None:
        file_ids = {f.filename: uuid.UUID(f.file_id) for f in data.files}
        rows: list[dict[str, Any]] = [
            {
                "id": uuid.uuid4(),
                "incident_id": incident_id,
                "uploaded_file_id": file_ids.get(e.source_file or ""),
                "line_number": e.line_number,
                "timestamp": e.timestamp,
                "level": e.level.value,
                "service": (e.service or None) and e.service[:120],
                "message": e.message[:20000],
                "raw": e.raw[:20000],
                "error_code": e.error_code,
                "trace_id": e.trace_id,
                "source_file": e.source_file,
                "attributes": e.attributes,
            }
            for e in result.entries
        ]
        structured = result.model_dump(mode="json", exclude={"entries"})
        with self.session_factory() as db, db.begin():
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
            # `analysis` mirrors IncidentState so Milestone 2 can extend it without migrations.
            incident.analysis = {
                "structured_logs": structured,
                "execution_status": IncidentStatus.COMPLETED.value,
                "pending_agents": ["remediation", "cookbook", "jira", "notification"],
            }
            incident.total_tokens = result.usage.prompt_tokens + result.usage.completion_tokens
            incident.total_cost_usd = result.usage.cost_usd
            incident.status = IncidentStatus.COMPLETED.value
            incident.completed_at = datetime.now(UTC)
            incident.duration_ms = int((time.monotonic() - started) * 1000)

    def _mark_failed(self, incident_id: uuid.UUID, error: str, started: float) -> None:
        with self.session_factory() as db, db.begin():
            incident = db.get(Incident, incident_id)
            if incident:
                incident.status = IncidentStatus.FAILED.value
                incident.error = error[:4000]
                incident.completed_at = datetime.now(UTC)
                incident.duration_ms = int((time.monotonic() - started) * 1000)


def recover_interrupted_incidents(session_factory: sessionmaker[Session]) -> int:
    """On startup, fail incidents left running by a crash/restart so they never hang forever."""
    with session_factory() as db, db.begin():
        stuck = db.execute(
            update(Incident)
            .where(
                Incident.status.in_([IncidentStatus.RUNNING.value, IncidentStatus.PENDING.value])
            )
            .values(
                status=IncidentStatus.FAILED.value,
                error="Analysis interrupted by a service restart. Start a new analysis.",
                completed_at=datetime.now(UTC),
            )
            .returning(Incident.id)
        ).all()
        return len(stuck)
