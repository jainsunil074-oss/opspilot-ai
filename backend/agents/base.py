"""Common agent contract. Agents are pure: typed input in, typed output out, no DB or HTTP access.

Persistence, retries and execution tracking are handled by the orchestration layer, which keeps
every agent independently unit-testable.
"""

from __future__ import annotations

from typing import Protocol, TypeVar

from pydantic import BaseModel

from backend.schemas.common import AgentName

InT = TypeVar("InT", bound=BaseModel, contravariant=True)
OutT = TypeVar("OutT", bound=BaseModel)


class AgentError(Exception):
    """Raised by an agent when it cannot produce a valid output. `retryable` guides the runner."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class Agent(Protocol[InT, OutT]):
    name: AgentName

    def run(self, data: InT) -> OutT: ...

    def summarize_input(self, data: InT) -> dict[str, object]: ...

    def summarize_output(self, result: OutT) -> dict[str, object]: ...
