"""Incident CRUD, filtering, and dashboard aggregation. All queries are tenant-scoped."""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import Date, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session

from backend.core.exceptions import ConflictError, NotFoundError, ValidationFailedError
from backend.schemas.api import (
    AgentExecutionOut,
    AgentStat,
    ApprovalOut,
    ClassifiedIssueOut,
    DashboardStats,
    IncidentDetail,
    IncidentFileRef,
    IncidentPage,
    IncidentSummary,
    LogEntryOut,
    ServiceCount,
    TrendPoint,
)
from backend.schemas.common import AgentName, AgentStatus, IncidentStatus, LogLevel, Severity
from database.models import AgentExecution, Incident, IncidentFile, LogEntry, UploadedFile, User

_ACTIVE = [
    IncidentStatus.PENDING.value,
    IncidentStatus.RUNNING.value,
    IncidentStatus.AWAITING_APPROVAL.value,
]


class IncidentService:
    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------ commands
    def create(self, user: User, file_ids: list[uuid.UUID], title: str | None) -> Incident:
        unique_ids = list(dict.fromkeys(file_ids))
        files = list(
            self.db.scalars(
                select(UploadedFile).where(
                    UploadedFile.id.in_(unique_ids), UploadedFile.tenant_id == user.tenant_id
                )
            )
        )
        if len(files) != len(unique_ids):
            raise NotFoundError("One or more uploaded files were not found")
        names = ", ".join(f.filename for f in files)
        incident = Incident(
            tenant_id=user.tenant_id,
            created_by=user.id,
            title=(title or f"Log analysis: {names}")[:200],
            status=IncidentStatus.PENDING.value,
        )
        self.db.add(incident)
        self.db.flush()
        for f in files:
            self.db.add(IncidentFile(incident_id=incident.id, uploaded_file_id=f.id))
        self.db.flush()
        return incident

    def resolve(self, tenant_id: uuid.UUID, incident_id: uuid.UUID) -> Incident:
        incident = self.get(tenant_id, incident_id)
        if incident.status not in (
            IncidentStatus.COMPLETED.value,
            IncidentStatus.AWAITING_APPROVAL.value,
        ):
            raise ConflictError(f"Cannot resolve an incident in status '{incident.status}'")
        incident.status = IncidentStatus.RESOLVED.value
        incident.resolved_at = datetime.now(UTC)
        return incident

    # ------------------------------------------------------------------ queries
    def get(self, tenant_id: uuid.UUID, incident_id: uuid.UUID) -> Incident:
        incident = self.db.scalar(
            select(Incident).where(Incident.id == incident_id, Incident.tenant_id == tenant_id)
        )
        if incident is None:  # same response for "missing" and "other tenant": no enumeration
            raise NotFoundError("Incident not found")
        return incident

    def search(
        self,
        tenant_id: uuid.UUID,
        *,
        q: str | None = None,
        severity: list[Severity] | None = None,
        status: list[IncidentStatus] | None = None,
        service: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> IncidentPage:
        if date_from and date_to and date_from > date_to:
            raise ValidationFailedError("date_from must be before date_to")
        filters = [Incident.tenant_id == tenant_id]
        if q:
            pattern = f"%{q.replace('%', r'\%').replace('_', r'\_')}%"
            filters.append(
                or_(Incident.title.ilike(pattern), Incident.error_summary.ilike(pattern))
            )
        if severity:
            filters.append(Incident.severity.in_([s.value for s in severity]))
        if status:
            filters.append(Incident.status.in_([s.value for s in status]))
        if service:
            filters.append(Incident.affected_services.contains([service]))
        if date_from:
            filters.append(Incident.created_at >= date_from)
        if date_to:
            filters.append(Incident.created_at <= date_to)
        where = and_(*filters)
        total = self.db.scalar(select(func.count()).select_from(Incident).where(where)) or 0
        rows = self.db.scalars(
            select(Incident)
            .where(where)
            .order_by(Incident.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return IncidentPage(
            items=[IncidentSummary.model_validate(r) for r in rows],
            total=total,
            page=page,
            page_size=page_size,
        )

    def log_entries(
        self,
        tenant_id: uuid.UUID,
        incident_id: uuid.UUID,
        *,
        levels: list[LogLevel] | None,
        limit: int,
        offset: int,
    ) -> list[LogEntryOut]:
        self.get(tenant_id, incident_id)
        stmt = select(LogEntry).where(LogEntry.incident_id == incident_id)
        if levels:
            stmt = stmt.where(LogEntry.level.in_([lvl.value for lvl in levels]))
        stmt = stmt.order_by(LogEntry.source_file, LogEntry.line_number).offset(offset).limit(limit)
        return [LogEntryOut.model_validate(e) for e in self.db.scalars(stmt)]

    def services(self, tenant_id: uuid.UUID) -> list[str]:
        values = self.db.scalars(
            select(Incident.affected_services).where(Incident.tenant_id == tenant_id).limit(2000)
        )
        return sorted({s for services in values for s in services})

    def dashboard(self, tenant_id: uuid.UUID, days: int = 30) -> DashboardStats:
        t = Incident.tenant_id == tenant_id
        by_sev: dict[str, int] = {
            str(severity): int(count)
            for severity, count in self.db.execute(
                select(Incident.severity, func.count())
                .where(t, Incident.severity.is_not(None))
                .group_by(Incident.severity)
            ).all()
        }
        status_counts: dict[str, int] = {
            str(status): int(count)
            for status, count in self.db.execute(
                select(Incident.status, func.count()).where(t).group_by(Incident.status)
            ).all()
        }
        totals = self.db.execute(
            select(
                func.count(),
                func.avg(Incident.duration_ms).filter(
                    Incident.status != IncidentStatus.FAILED.value
                ),
                func.coalesce(func.sum(Incident.total_tokens), 0),
                func.coalesce(func.sum(Incident.total_cost_usd), 0.0),
            ).where(t)
        ).one()
        since = datetime.now(UTC) - timedelta(days=days)
        day = cast(Incident.created_at, Date)
        trend_rows = self.db.execute(
            select(day, Incident.severity, func.count())
            .where(t, Incident.created_at >= since, Incident.severity.is_not(None))
            .group_by(day, Incident.severity)
            .order_by(day)
        ).all()
        service_counter: Counter[str] = Counter()
        for services in self.db.scalars(
            select(Incident.affected_services)
            .where(t)
            .order_by(Incident.created_at.desc())
            .limit(1000)
        ):
            service_counter.update(services)
        agent_rows = self.db.execute(
            select(
                AgentExecution.agent_name,
                func.count(),
                func.sum(case((AgentExecution.status == AgentStatus.SUCCEEDED.value, 1), else_=0)),
                func.sum(case((AgentExecution.status == AgentStatus.FAILED.value, 1), else_=0)),
                func.avg(AgentExecution.duration_ms),
            )
            .join(Incident, Incident.id == AgentExecution.incident_id)
            .where(t)
            .group_by(AgentExecution.agent_name)
        ).all()
        agent_map = {row[0]: row for row in agent_rows}
        agent_stats = []
        for name in AgentName:
            row = agent_map.get(name.value)
            agent_stats.append(
                AgentStat(
                    agent_name=name,
                    runs=int(row[1]) if row else 0,
                    succeeded=int(row[2] or 0) if row else 0,
                    failed=int(row[3] or 0) if row else 0,
                    avg_duration_ms=float(row[4]) if row and row[4] is not None else None,
                )
            )
        return DashboardStats(
            total_incidents=int(totals[0]),
            by_severity={s.value: int(by_sev.get(s.value, 0)) for s in Severity},
            resolved=int(status_counts.get(IncidentStatus.RESOLVED.value, 0)),
            active_investigations=sum(int(status_counts.get(s, 0)) for s in _ACTIVE),
            failed=int(status_counts.get(IncidentStatus.FAILED.value, 0)),
            avg_analysis_duration_ms=float(totals[1]) if totals[1] is not None else None,
            trends=[TrendPoint(date=d.isoformat(), severity=s, count=c) for d, s, c in trend_rows],
            top_services=[
                ServiceCount(service=s, count=c) for s, c in service_counter.most_common(10)
            ],
            agent_stats=agent_stats,
            total_tokens=int(totals[2]),
            total_cost_usd=round(float(totals[3]), 6),
        )


def to_detail(incident: Incident) -> IncidentDetail:
    summary = IncidentSummary.model_validate(incident)
    return IncidentDetail(
        **summary.model_dump(),
        level_counts=incident.level_counts or {},
        parse_stats=incident.parse_stats or {},
        analysis=incident.analysis or {},
        error=incident.error,
        total_tokens=incident.total_tokens,
        total_cost_usd=incident.total_cost_usd,
        files=[
            IncidentFileRef(id=f.id, filename=f.filename, file_format=f.file_format)
            for f in incident.files
        ],
        issues=[
            ClassifiedIssueOut.model_validate(i)
            for i in sorted(
                incident.issues, key=lambda i: (Severity(i.severity).rank, i.count), reverse=True
            )
        ],
        agents=[AgentExecutionOut.model_validate(a) for a in incident.agent_executions],
        approval_status=incident.approval_status,
        approvals=[ApprovalOut.model_validate(a) for a in incident.approvals],
    )
