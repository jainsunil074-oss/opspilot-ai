"""Runs incident analyses through the LangGraph workflow (background tasks)."""

from __future__ import annotations

import threading
import uuid
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from backend.agents.cookbook import CookbookAgent
from backend.agents.log_reader import LangChainSemanticClassifier, LogReaderAgent
from backend.agents.remediation import RemediationAgent
from backend.core.config import Settings
from backend.core.llm import get_chat_model
from backend.core.logging import get_logger, incident_id_ctx
from backend.graph.nodes import WorkflowDeps, WorkflowNodes
from backend.graph.workflow import build_workflow
from backend.rag.embeddings import Embedder, get_embedder
from backend.schemas.common import IncidentStatus
from backend.services.execution_tracker import ExecutionTracker
from backend.services.incident_store import IncidentStore
from backend.services.integrations import IntegrationFactory
from backend.tools.log_classifier import SeverityClassifier
from backend.tools.log_parser import LogParser
from database.models import Incident

logger = get_logger(__name__)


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
        *,
        checkpointer: BaseCheckpointSaver[Any] | None = None,
        integrations: IntegrationFactory | None = None,
        embedder: Embedder | None = None,
        tracker: ExecutionTracker | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.store = IncidentStore(session_factory)
        self.integrations = integrations or IntegrationFactory(settings)
        self.embedder = embedder or get_embedder(settings)
        self.tracker = tracker or ExecutionTracker(session_factory)
        self._checkpointer = checkpointer
        self._graph: Any = None
        self._lock = threading.Lock()

    @property
    def graph(self) -> Any:
        with self._lock:
            if self._graph is None:
                if self._checkpointer is None:
                    from backend.graph.checkpointer import create_postgres_checkpointer

                    self._checkpointer, self._pool = create_postgres_checkpointer(self.settings)
                chat = get_chat_model(self.settings)
                deps = WorkflowDeps(
                    settings=self.settings,
                    store=self.store,
                    tracker=self.tracker,
                    log_reader=build_log_reader(self.settings),
                    remediation=RemediationAgent(chat, self.settings.llm_model),
                    cookbook=CookbookAgent(chat, self.settings.llm_model),
                    embedder=self.embedder,
                    integrations=self.integrations,
                )
                self._graph = build_workflow(WorkflowNodes(deps), self._checkpointer)
            return self._graph

    @staticmethod
    def _config(incident_id: uuid.UUID) -> dict[str, Any]:
        return {"configurable": {"thread_id": str(incident_id)}, "recursion_limit": 40}

    def _invoke(self, incident_id: uuid.UUID, payload: Any) -> None:
        token = incident_id_ctx.set(str(incident_id))
        try:
            self.graph.invoke(payload, self._config(incident_id))
            snapshot = self.graph.get_state(self._config(incident_id))
            if snapshot.next:
                logger.info("incident_awaiting_approval", extra={"next": list(snapshot.next)})
            else:
                logger.info("incident_analysis_completed")
        except Exception as exc:
            logger.exception("incident_analysis_failed")
            self.store.mark_failed(incident_id, f"{type(exc).__name__}: {exc}")
        finally:
            incident_id_ctx.reset(token)

    # ------------------------------------------------------------------ public API
    def run(self, incident_id: uuid.UUID) -> None:
        self._invoke(incident_id, {"incident_id": str(incident_id)})

    def resume(self, incident_id: uuid.UUID, decision: dict[str, Any]) -> None:
        """Continue a workflow paused at the approval gate."""
        self._invoke(incident_id, Command(resume=decision))

    def has_checkpoint(self, incident_id: uuid.UUID) -> bool:
        return bool(self.graph.get_state(self._config(incident_id)).values)

    def recover(self) -> int:
        """After a restart: resume interrupted runs from their checkpoint; restart those without one."""
        with self.session_factory() as db:
            ids = list(
                db.scalars(
                    select(Incident.id).where(
                        Incident.status.in_(
                            [IncidentStatus.RUNNING.value, IncidentStatus.PENDING.value]
                        )
                    )
                )
            )
        for incident_id in ids:
            if self.has_checkpoint(incident_id):
                logger.warning(
                    "resuming_interrupted_incident", extra={"incident_id": str(incident_id)}
                )
                threading.Thread(target=self._invoke, args=(incident_id, None), daemon=True).start()
            else:
                threading.Thread(target=self.run, args=(incident_id,), daemon=True).start()
        return len(ids)


def claim_for_decision(db: Session, incident_id: uuid.UUID, tenant_id: uuid.UUID) -> bool:
    """Atomically move awaiting_approval -> running so only one approve/reject wins."""
    claimed = db.execute(
        update(Incident)
        .where(
            Incident.id == incident_id,
            Incident.tenant_id == tenant_id,
            Incident.status == IncidentStatus.AWAITING_APPROVAL.value,
        )
        .values(status=IncidentStatus.RUNNING.value)
        .returning(Incident.id)
    ).first()
    return claimed is not None
