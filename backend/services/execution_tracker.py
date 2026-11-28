"""Runs an agent with retries and persists an AgentExecution record for every run."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from backend.agents.base import Agent, AgentError
from backend.core.logging import get_logger
from backend.schemas.agents import TokenUsage
from backend.schemas.common import AgentStatus
from database.models import AgentExecution

logger = get_logger(__name__)


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, AgentError):
        return exc.retryable
    # Network-ish failures from LLM / HTTP clients are worth retrying.
    return type(exc).__name__ in {
        "APITimeoutError",
        "APIConnectionError",
        "RateLimitError",
        "TimeoutException",
        "ConnectError",
        "ReadTimeout",
    }


class ExecutionTracker:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        max_attempts: int = 3,
        backoff_seconds: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.session_factory = session_factory
        self.max_attempts = max_attempts
        self.backoff_seconds = backoff_seconds
        self.sleep = sleep

    def run[
        InT: BaseModel, OutT: BaseModel
    ](self, incident_id: uuid.UUID, agent: Agent[InT, OutT], data: InT) -> OutT:
        execution_id = self._start(incident_id, agent, data)
        started = time.monotonic()
        attempt = 0
        while True:
            try:
                result = agent.run(data)
            except Exception as exc:
                attempt += 1
                if attempt < self.max_attempts and _is_retryable(exc):
                    logger.warning(
                        "agent_retry",
                        extra={
                            "agent": agent.name.value,
                            "attempt": attempt,
                            "error": str(exc)[:300],
                        },
                    )
                    self._update(execution_id, retry_count=attempt)
                    self.sleep(self.backoff_seconds * 2 ** (attempt - 1))
                    continue
                self._finish(
                    execution_id,
                    started,
                    AgentStatus.FAILED,
                    error=f"{type(exc).__name__}: {exc}"[:2000],
                    retry_count=attempt - 1,
                )
                raise
            usage = getattr(result, "usage", None) or TokenUsage()
            self._finish(
                execution_id,
                started,
                AgentStatus.SUCCEEDED,
                output_summary=agent.summarize_output(result),
                retry_count=attempt,
                usage=usage,
            )
            return result

    def record_skipped(self, incident_id: uuid.UUID, agent_name: str, reason: str) -> None:
        now = datetime.now(UTC)
        with self.session_factory() as db, db.begin():
            db.add(
                AgentExecution(
                    incident_id=incident_id,
                    agent_name=agent_name,
                    status=AgentStatus.SKIPPED.value,
                    started_at=now,
                    completed_at=now,
                    duration_ms=0,
                    output_summary={"reason": reason},
                )
            )

    # ------------------------------------------------------------------ persistence
    def _start(self, incident_id: uuid.UUID, agent: Agent[Any, Any], data: BaseModel) -> uuid.UUID:
        with self.session_factory() as db, db.begin():
            execution = AgentExecution(
                incident_id=incident_id,
                agent_name=agent.name.value,
                status=AgentStatus.RUNNING.value,
                started_at=datetime.now(UTC),
                input_summary=agent.summarize_input(data),
            )
            db.add(execution)
            db.flush()
            return execution.id

    def _update(self, execution_id: uuid.UUID, **fields: Any) -> None:
        with self.session_factory() as db, db.begin():
            execution = db.get(AgentExecution, execution_id)
            if execution:
                for key, value in fields.items():
                    setattr(execution, key, value)

    def _finish(
        self,
        execution_id: uuid.UUID,
        started: float,
        status: AgentStatus,
        *,
        output_summary: dict[str, Any] | None = None,
        error: str | None = None,
        retry_count: int = 0,
        usage: TokenUsage | None = None,
    ) -> None:
        usage = usage or TokenUsage()
        self._update(
            execution_id,
            status=status.value,
            completed_at=datetime.now(UTC),
            duration_ms=int((time.monotonic() - started) * 1000),
            output_summary=output_summary or {},
            error=error,
            retry_count=max(0, retry_count),
            model=usage.model,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            cost_usd=usage.cost_usd,
        )
