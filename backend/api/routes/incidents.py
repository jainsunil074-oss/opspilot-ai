from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from backend.api.deps import client_ip, get_current_user, get_db, require_role
from backend.core.exceptions import ConflictError
from backend.schemas.api import (
    AgentExecutionOut,
    AnalyzeRequest,
    AnalyzeResponse,
    ApprovalOut,
    DecisionRequest,
    IncidentDetail,
    IncidentPage,
    IncidentSummary,
    LogEntryOut,
)
from backend.schemas.common import ApiResponse, IncidentStatus, LogLevel, Role, Severity, ok
from backend.services.analysis_runner import claim_for_decision
from backend.services.audit import record_audit
from backend.services.incident_service import IncidentService, to_detail
from database.models import User
from database.session import get_session_factory

router = APIRouter(prefix="/api/incidents", tags=["incidents"])

SSE_POLL_SECONDS = 1.0
SSE_HEARTBEAT_SECONDS = 15.0
SSE_MAX_SECONDS = 15 * 60


@router.post(
    "/analyze",
    response_model=ApiResponse[AnalyzeResponse],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start asynchronous analysis; returns the incident ID immediately",
)
def analyze(
    body: AnalyzeRequest,
    request: Request,
    background: BackgroundTasks,
    user: User = Depends(require_role(Role.ENGINEER)),
    db: Session = Depends(get_db),
) -> ApiResponse[AnalyzeResponse]:
    incident = IncidentService(db).create(user, body.file_ids, body.title)
    record_audit(
        db,
        "incident.analysis_started",
        tenant_id=user.tenant_id,
        user_id=user.id,
        resource_type="incident",
        resource_id=incident.id,
        details={"files": [str(f) for f in body.file_ids]},
        ip_address=client_ip(request),
    )
    db.commit()  # must be visible to the background worker before it starts
    background.add_task(request.app.state.analysis_runner.run, incident.id)
    return ok(
        AnalyzeResponse(
            incident_id=incident.id,
            status=IncidentStatus.PENDING,
            stream_url=f"/api/incidents/{incident.id}/stream",
        )
    )


@router.get("", response_model=ApiResponse[IncidentPage])
def list_incidents(
    q: str | None = Query(default=None, max_length=200),
    severity: list[Severity] | None = Query(default=None),
    status_: list[IncidentStatus] | None = Query(default=None, alias="status"),
    service: str | None = Query(default=None, max_length=120),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApiResponse[IncidentPage]:
    result = IncidentService(db).search(
        user.tenant_id,
        q=q,
        severity=severity,
        status=status_,
        service=service,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )
    return ok(result)


@router.get(
    "/services", response_model=ApiResponse[list[str]], summary="Distinct affected services"
)
def list_services(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ApiResponse[list[str]]:
    return ok(IncidentService(db).services(user.tenant_id))


@router.get("/{incident_id}", response_model=ApiResponse[IncidentDetail])
def get_incident(
    incident_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ApiResponse[IncidentDetail]:
    return ok(to_detail(IncidentService(db).get(user.tenant_id, incident_id)))


@router.get("/{incident_id}/agents", response_model=ApiResponse[list[AgentExecutionOut]])
def get_agents(
    incident_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ApiResponse[list[AgentExecutionOut]]:
    incident = IncidentService(db).get(user.tenant_id, incident_id)
    return ok([AgentExecutionOut.model_validate(a) for a in incident.agent_executions])


@router.get("/{incident_id}/logs", response_model=ApiResponse[list[LogEntryOut]])
def get_logs(
    incident_id: uuid.UUID,
    level: list[LogLevel] | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApiResponse[list[LogEntryOut]]:
    entries = IncidentService(db).log_entries(
        user.tenant_id, incident_id, levels=level, limit=limit, offset=offset
    )
    return ok(entries, limit=limit, offset=offset)


@router.post("/{incident_id}/resolve", response_model=ApiResponse[IncidentSummary])
def resolve_incident(
    incident_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role(Role.ENGINEER)),
    db: Session = Depends(get_db),
) -> ApiResponse[IncidentSummary]:
    incident = IncidentService(db).resolve(user.tenant_id, incident_id)
    record_audit(
        db,
        "incident.resolved",
        tenant_id=user.tenant_id,
        user_id=user.id,
        resource_type="incident",
        resource_id=incident.id,
        ip_address=client_ip(request),
    )
    return ok(IncidentSummary.model_validate(incident))


# ---------------------------------------------------------------- human approval
def _decide(
    approved: bool,
    incident_id: uuid.UUID,
    body: DecisionRequest | None,
    request: Request,
    background: BackgroundTasks,
    user: User,
    db: Session,
) -> ApiResponse[ApprovalOut]:
    incident = IncidentService(db).get(user.tenant_id, incident_id)  # 404 across tenants
    if not claim_for_decision(db, incident.id, user.tenant_id):
        raise ConflictError(f"Incident is not awaiting approval (status: {incident.status})")
    approval = next((a for a in reversed(incident.approvals) if a.status == "pending"), None)
    if approval is None:
        raise ConflictError("No pending approval found for this incident")
    decision = "approved" if approved else "rejected"
    approval.status = decision
    approval.decided_by = user.id
    approval.decided_at = datetime.now(UTC)
    approval.comment = body.comment if body else None
    incident.approval_status = decision
    record_audit(
        db,
        f"incident.{decision}",
        tenant_id=user.tenant_id,
        user_id=user.id,
        resource_type="incident",
        resource_id=incident.id,
        details={"actions": approval.action_type, "comment": approval.comment},
        ip_address=client_ip(request),
    )
    db.commit()
    background.add_task(
        request.app.state.analysis_runner.resume,
        incident.id,
        {"approved": approved, "by": str(user.id)},
    )
    return ok(ApprovalOut.model_validate(approval))


@router.post(
    "/{incident_id}/approve",
    response_model=ApiResponse[ApprovalOut],
    summary="Approve pending external actions (JIRA ticket / Slack notification)",
)
def approve(
    incident_id: uuid.UUID,
    request: Request,
    background: BackgroundTasks,
    body: DecisionRequest | None = None,
    user: User = Depends(require_role(Role.ENGINEER)),
    db: Session = Depends(get_db),
) -> ApiResponse[ApprovalOut]:
    return _decide(True, incident_id, body, request, background, user, db)


@router.post(
    "/{incident_id}/reject",
    response_model=ApiResponse[ApprovalOut],
    summary="Reject pending external actions; the analysis completes without them",
)
def reject(
    incident_id: uuid.UUID,
    request: Request,
    background: BackgroundTasks,
    body: DecisionRequest | None = None,
    user: User = Depends(require_role(Role.ENGINEER)),
    db: Session = Depends(get_db),
) -> ApiResponse[ApprovalOut]:
    return _decide(False, incident_id, body, request, background, user, db)


# ---------------------------------------------------------------- SSE
def _snapshot(tenant_id: uuid.UUID, incident_id: uuid.UUID) -> dict[str, object]:
    with get_session_factory()() as db:
        incident = IncidentService(db).get(tenant_id, incident_id)
        return {
            "incident_id": str(incident.id),
            "status": incident.status,
            "severity": incident.severity,
            "error": incident.error,
            "agents": [
                AgentExecutionOut.model_validate(a).model_dump(mode="json")
                for a in incident.agent_executions
            ],
        }


def _sse(event: str, data: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@router.get(
    "/{incident_id}/stream",
    summary="Server-Sent Events: live status + agent progress until the analysis finishes",
    response_class=StreamingResponse,
)
def stream_incident(
    incident_id: uuid.UUID, request: Request, user: User = Depends(get_current_user)
) -> StreamingResponse:
    tenant_id = user.tenant_id
    # Fail fast with a 404 (not a broken stream) when the incident is not visible to this tenant.
    _snapshot(tenant_id, incident_id)

    async def events() -> AsyncIterator[str]:
        started = last_beat = time.monotonic()
        last_payload: str | None = None
        while True:
            if await request.is_disconnected():
                return
            snapshot = await run_in_threadpool(_snapshot, tenant_id, incident_id)
            payload = json.dumps(snapshot, sort_keys=True, default=str)
            if payload != last_payload:
                last_payload = payload
                yield _sse("update", snapshot)
            status = IncidentStatus(str(snapshot["status"]))
            if (
                status is IncidentStatus.AWAITING_APPROVAL
            ):  # workflow paused: stream ends, UI shows approve/reject
                yield _sse("awaiting_approval", snapshot)
                return
            if status.is_terminal:
                yield _sse("complete", snapshot)
                return
            now = time.monotonic()
            if now - started > SSE_MAX_SECONDS:
                yield _sse("timeout", {"incident_id": str(incident_id)})
                return
            if now - last_beat > SSE_HEARTBEAT_SECONDS:
                last_beat = now
                yield ": keep-alive\n\n"
            await asyncio.sleep(SSE_POLL_SECONDS)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
