"""LangGraph node implementations. Nodes orchestrate; agents stay pure.

Failure policy: the Log Reader is mandatory (its failure fails the incident). Every later agent
degrades gracefully: the error is recorded in `errors` and the workflow continues.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Any

from langgraph.types import interrupt

from backend.agents.cookbook import CookbookAgent
from backend.agents.jira_agent import JiraTicketAgent
from backend.agents.log_reader import LogReaderAgent
from backend.agents.notification import NotificationAgent
from backend.agents.remediation import RemediationAgent
from backend.core.config import Settings
from backend.core.logging import get_logger
from backend.graph.state import IncidentState
from backend.rag.embeddings import Embedder
from backend.rag.knowledge_service import KnowledgeService
from backend.schemas.agents import (
    CookbookInput,
    Evidence,
    IncidentBrief,
    JiraTicketInput,
    NotificationInput,
    RemediationInput,
    RemediationOutput,
    RetrievedChunk,
)
from backend.schemas.common import AgentName, ApprovalStatus, IssueCategory, Severity
from backend.schemas.logs import ClassifiedIssue
from backend.services.execution_tracker import ExecutionTracker
from backend.services.incident_store import IncidentStore
from backend.services.integrations import IntegrationFactory, IntegrationService

logger = get_logger(__name__)
MAX_ISSUES_FOR_REMEDIATION = 8


@dataclass
class WorkflowDeps:
    settings: Settings
    store: IncidentStore
    tracker: ExecutionTracker
    log_reader: LogReaderAgent
    remediation: RemediationAgent
    cookbook: CookbookAgent
    embedder: Embedder
    integrations: IntegrationFactory


def _iid(state: IncidentState) -> uuid.UUID:
    return uuid.UUID(state["incident_id"])


def _history(agent: AgentName, status: str, detail: str = "") -> dict[str, list[Any]]:
    return {
        "agent_execution_history": [
            {"agent": agent.value, "status": status, "detail": detail[:300]}
        ]
    }


def fingerprint(state: IncidentState) -> str:
    issues = state.get("classified_issues") or [{}]
    top = issues[0]
    raw = f"{state.get('tenant_id')}|{state.get('primary_category')}|{top.get('service')}|{top.get('signature')}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


class WorkflowNodes:
    def __init__(self, deps: WorkflowDeps) -> None:
        self.d = deps

    # ------------------------------------------------------------------ 1. Log Reader
    def log_reader(self, state: IncidentState) -> dict[str, Any]:
        incident_id = _iid(state)
        tenant_id, title, data = self.d.store.start(incident_id)
        result = self.d.tracker.run(
            incident_id, self.d.log_reader, data
        )  # failure -> incident fails
        self.d.store.save_log_reader(incident_id, data, result)
        return {
            "tenant_id": str(tenant_id),
            "title": title,
            "uploaded_file_id": [f.file_id for f in data.files],
            "structured_logs": result.model_dump(mode="json", exclude={"entries", "issues"}),
            "classified_issues": [i.model_dump(mode="json") for i in result.issues[:20]],
            "severity": result.severity.value,
            "primary_category": result.primary_category.value,
            "services": result.services[:20],
            "summary": result.summary,
            "execution_status": "running",
            **_history(AgentName.LOG_READER, "succeeded", f"{len(result.issues)} issues"),
        }

    # ------------------------------------------------------------------ RAG retrieval
    def retrieve_context(self, state: IncidentState) -> dict[str, Any]:
        issues = state.get("classified_issues") or []
        if not issues:
            return {"retrieved_context": []}
        query = " ".join(
            [
                state.get("title", ""),
                (state.get("primary_category") or "").replace("_", " "),
                *(
                    f"{i.get('service') or ''} {' '.join(i.get('sample_messages', [])[:2])}"
                    for i in issues[:3]
                ),
            ]
        )
        try:
            with self.d.store.session_factory() as db:
                chunks = KnowledgeService(db, self.d.embedder).search(
                    uuid.UUID(state["tenant_id"]),
                    query[:4000],
                    top_k=self.d.settings.rag_top_k,
                    min_similarity=self.d.settings.rag_min_similarity,
                    include_suspicious=True,
                )
        except Exception as exc:
            logger.warning("rag_retrieval_failed", extra={"error": str(exc)[:200]})
            return {
                "retrieved_context": [],
                "errors": [f"Knowledge-base retrieval failed: {type(exc).__name__}"],
            }
        self.d.store.merge_analysis(
            _iid(state),
            retrieved_context=[
                {**c.reference().model_dump(), "suspicious": c.suspicious} for c in chunks
            ],
        )
        return {"retrieved_context": [c.model_dump() for c in chunks]}

    # ------------------------------------------------------------------ 2. Remediation
    def remediation(self, state: IncidentState) -> dict[str, Any]:
        incident_id = _iid(state)
        issues = [ClassifiedIssue.model_validate(i) for i in (state.get("classified_issues") or [])]
        if not issues:
            self.d.tracker.record_skipped(
                incident_id, AgentName.REMEDIATION.value, "no error/warning issues found"
            )
            return {"remediation": None, **_history(AgentName.REMEDIATION, "skipped")}
        data = RemediationInput(
            incident_id=str(incident_id),
            title=state.get("title", ""),
            severity=Severity(state["severity"]),
            primary_category=IssueCategory(state["primary_category"]),
            services=state.get("services", []),
            summary=state.get("summary", ""),
            issues=issues[:MAX_ISSUES_FOR_REMEDIATION],
            context=[RetrievedChunk.model_validate(c) for c in state.get("retrieved_context", [])],
        )
        try:
            result = self.d.tracker.run(incident_id, self.d.remediation, data)
        except Exception as exc:
            return {
                "remediation": None,
                "errors": [f"Remediation agent failed: {exc}"],
                **_history(AgentName.REMEDIATION, "failed", str(exc)),
            }
        self.d.store.save_remediation(incident_id, result)
        dumped = result.model_dump(mode="json")
        return {
            "remediation": dumped,
            "root_cause": dumped["root_cause"],
            "remediation_recommendations": dumped["recommendations"],
            **_history(AgentName.REMEDIATION, "succeeded", result.method),
        }

    # ------------------------------------------------------------------ 3. Cookbook
    def cookbook(self, state: IncidentState) -> dict[str, Any]:
        incident_id = _iid(state)
        if not state.get("remediation"):
            self.d.tracker.record_skipped(
                incident_id, AgentName.COOKBOOK.value, "no remediation available"
            )
            return {"cookbook": None, **_history(AgentName.COOKBOOK, "skipped")}
        data = CookbookInput(
            incident_id=str(incident_id),
            title=state.get("title", ""),
            severity=Severity(state["severity"]),
            primary_category=IssueCategory(state["primary_category"]),
            services=state.get("services", []),
            remediation=RemediationOutput.model_validate(state["remediation"]),
        )
        try:
            result = self.d.tracker.run(incident_id, self.d.cookbook, data)
        except Exception as exc:
            return {
                "cookbook": None,
                "errors": [f"Cookbook agent failed: {exc}"],
                **_history(AgentName.COOKBOOK, "failed", str(exc)),
            }
        self.d.store.save_cookbook(incident_id, result)
        return {
            "cookbook": result.model_dump(mode="json"),
            **_history(AgentName.COOKBOOK, "succeeded"),
        }

    # ------------------------------------------------------------------ external action planning
    def plan_actions(self, state: IncidentState) -> dict[str, Any]:
        severity = Severity(state.get("severity", "LOW"))
        with self.d.store.session_factory() as db:
            service = IntegrationService(db, self.d.settings)
            slack_cfg, jira_cfg = service.slack(uuid.UUID(state["tenant_id"])), service.jira(
                uuid.UUID(state["tenant_id"])
            )
        jira_needed = severity is Severity.CRITICAL or (
            severity is Severity.HIGH and jira_cfg.create_for_high
        )
        slack_needed = severity.rank >= Severity(slack_cfg.notify_min_severity).rank
        jira_available = self.d.integrations.jira_client(jira_cfg) is not None
        slack_available = self.d.integrations.slack_client(slack_cfg) is not None

        def plan(needed: bool, available: bool, rule: str) -> dict[str, Any]:
            if not needed:
                reason = f"severity {severity.value} below threshold ({rule})"
            elif not available:
                reason = "integration not configured (set it up in Integration Settings or .env)"
            else:
                reason = (
                    "will run after approval"
                    if self.d.settings.require_approval
                    else "auto-approved"
                )
            return {
                "needed": needed,
                "available": available,
                "run": needed and available,
                "reason": reason,
            }

        actions = {
            "jira": plan(
                jira_needed,
                jira_available,
                "CRITICAL" + (" or HIGH" if jira_cfg.create_for_high else ""),
            ),
            "slack": plan(slack_needed, slack_available, f">= {slack_cfg.notify_min_severity}"),
        }
        self.d.store.merge_analysis(_iid(state), actions=actions)
        return {"actions": actions}

    # ------------------------------------------------------------------ human-in-the-loop
    def approval_gate(self, state: IncidentState) -> dict[str, Any]:
        incident_id = _iid(state)
        planned = [name for name, a in state.get("actions", {}).items() if a.get("run")]
        action_type = "+".join(planned)
        if not self.d.settings.require_approval:
            self.d.store.auto_approve(incident_id, action_type)
            return {"approval_status": ApprovalStatus.APPROVED.value}
        approval = self.d.store.approval_pending_or_create(incident_id, action_type)
        if approval.status != ApprovalStatus.PENDING.value:  # decided before a crash/resume
            return {"approval_status": approval.status}
        # Pauses the graph; state is checkpointed. Resumed by POST /approve or /reject.
        decision = interrupt(
            {"incident_id": str(incident_id), "actions": planned, "severity": state.get("severity")}
        )
        approved = bool(isinstance(decision, dict) and decision.get("approved"))
        return {
            "approval_status": (
                ApprovalStatus.APPROVED.value if approved else ApprovalStatus.REJECTED.value
            )
        }

    # ------------------------------------------------------------------ brief shared by JIRA + Slack
    def _brief(self, state: IncidentState) -> IncidentBrief:
        rem = state.get("remediation") or {}
        rc = rem.get("root_cause") or {}
        evidence = [Evidence.model_validate(e) for e in rc.get("evidence", [])]
        if not evidence:
            evidence = [
                Evidence(
                    line_number=(i.get("line_numbers") or [None])[0],
                    excerpt=(i.get("sample_messages") or [i.get("signature", "")])[0][:300],
                )
                for i in (state.get("classified_issues") or [])[:3]
            ]
        return IncidentBrief(
            incident_id=state["incident_id"],
            title=state.get("title", ""),
            severity=Severity(state["severity"]),
            primary_category=IssueCategory(state["primary_category"]),
            services=state.get("services", []),
            summary=state.get("summary", ""),
            root_cause=rc.get("summary"),
            root_cause_confidence=rc.get("confidence"),
            recommendations=[r["title"] for r in rem.get("recommendations", [])],
            evidence=evidence,
            incident_url=f"{self.d.settings.frontend_url.rstrip('/')}/incidents?id={state['incident_id']}",
        )

    # ------------------------------------------------------------------ 4. JIRA
    def jira(self, state: IncidentState) -> dict[str, Any]:
        incident_id, tenant_id = _iid(state), uuid.UUID(state["tenant_id"])
        plan = state.get("actions", {}).get("jira", {})
        if not plan.get("run"):
            self.d.tracker.record_skipped(
                incident_id, AgentName.JIRA.value, plan.get("reason", "not required")
            )
            return {
                "jira_ticket": {"created": False, "skipped_reason": plan.get("reason")},
                **_history(AgentName.JIRA, "skipped"),
            }
        with self.d.store.session_factory() as db:
            cfg = IntegrationService(db, self.d.settings).jira(tenant_id)
        client = self.d.integrations.jira_client(cfg)
        assert client is not None
        fp = fingerprint(state)
        existing = self.d.store.find_ticket(
            incident_id, tenant_id, fp, self.d.settings.jira_dedup_hours
        )
        agent = JiraTicketAgent(
            client, project_key=cfg.project_key or "DEMO", issue_type=cfg.issue_type
        )
        data = JiraTicketInput(
            brief=self._brief(state),
            dedup_key=fp,
            existing_issue_key=existing[0] if existing else None,
            existing_issue_url=existing[1] if existing else None,
        )
        try:
            result = self.d.tracker.run(incident_id, agent, data)
        except Exception as exc:
            self.d.store.save_ticket(incident_id, fp, None, str(exc)[:2000])
            failure = {"created": False, "error": str(exc)[:500]}
            self.d.store.merge_analysis(incident_id, jira_ticket=failure)
            return {
                "jira_ticket": failure,
                "errors": [f"JIRA ticket failed: {exc}"],
                **_history(AgentName.JIRA, "failed", str(exc)),
            }
        self.d.store.save_ticket(incident_id, fp, result)
        dumped = result.model_dump(mode="json", exclude={"request_payload"})
        self.d.store.merge_analysis(incident_id, jira_ticket=dumped)
        return {
            "jira_ticket": dumped,
            **_history(AgentName.JIRA, "succeeded", result.issue_key or ""),
        }

    # ------------------------------------------------------------------ 5. Notification
    def notification(self, state: IncidentState) -> dict[str, Any]:
        incident_id, tenant_id = _iid(state), uuid.UUID(state["tenant_id"])
        plan = state.get("actions", {}).get("slack", {})
        if not plan.get("run"):
            self.d.tracker.record_skipped(
                incident_id, AgentName.NOTIFICATION.value, plan.get("reason", "not required")
            )
            return {
                "slack_notification": {"sent": False, "skipped_reason": plan.get("reason")},
                **_history(AgentName.NOTIFICATION, "skipped"),
            }
        with self.d.store.session_factory() as db:
            cfg = IntegrationService(db, self.d.settings).slack(tenant_id)
        client = self.d.integrations.slack_client(cfg)
        assert client is not None
        fp = fingerprint(state)
        ticket = state.get("jira_ticket") or {}
        agent = NotificationAgent(client, channel_id=cfg.channel_id or "demo-channel")
        data = NotificationInput(
            brief=self._brief(state),
            dedup_key=fp,
            jira_issue_key=ticket.get("issue_key"),
            jira_issue_url=ticket.get("issue_url"),
            already_sent_ts=self.d.store.find_notification(
                incident_id, tenant_id, fp, self.d.settings.slack_dedup_minutes
            ),
        )
        try:
            result = self.d.tracker.run(incident_id, agent, data)
        except Exception as exc:
            self.d.store.save_notification(incident_id, fp, None, str(exc)[:2000])
            failure = {"sent": False, "error": str(exc)[:500]}
            self.d.store.merge_analysis(incident_id, slack_notification=failure)
            return {
                "slack_notification": failure,
                "errors": [f"Slack notification failed: {exc}"],
                **_history(AgentName.NOTIFICATION, "failed", str(exc)),
            }
        self.d.store.save_notification(incident_id, fp, result)
        dumped = result.model_dump(mode="json")
        self.d.store.merge_analysis(incident_id, slack_notification=dumped)
        return {"slack_notification": dumped, **_history(AgentName.NOTIFICATION, "succeeded")}

    # ------------------------------------------------------------------ skip / finalize
    def skip_external(self, state: IncidentState) -> dict[str, Any]:
        incident_id = _iid(state)
        rejected = state.get("approval_status") == ApprovalStatus.REJECTED.value
        updates: dict[str, Any] = {}
        for key, agent, field in (
            ("jira", AgentName.JIRA, "jira_ticket"),
            ("slack", AgentName.NOTIFICATION, "slack_notification"),
        ):
            reason = (
                "rejected by approver"
                if rejected
                else state.get("actions", {}).get(key, {}).get("reason", "not required")
            )
            self.d.tracker.record_skipped(incident_id, agent.value, reason)
            updates[field] = {"skipped_reason": reason}
        if not rejected:
            updates["approval_status"] = ApprovalStatus.NOT_REQUIRED.value
        return updates

    def finalize(self, state: IncidentState) -> dict[str, Any]:
        self.d.store.finalize(_iid(state), dict(state))
        return {"execution_status": "completed"}
