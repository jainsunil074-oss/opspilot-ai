"""LLM provider abstraction. Agents depend on LangChain's BaseChatModel interface, never on a vendor SDK."""

from __future__ import annotations

import os
from typing import Any

from langchain_core.language_models import BaseChatModel

from backend.core.config import Settings
from backend.schemas.agents import TokenUsage

# USD per 1M tokens (input, output). Unknown models are tracked with cost 0 and flagged in logs.
MODEL_PRICING: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "gpt-4.1-nano": (0.10, 0.40),
}


def estimate_cost(model: str | None, prompt_tokens: int, completion_tokens: int) -> float:
    if not model:
        return 0.0
    model = model.split("/", 1)[-1]  # gateway ids such as "openai/gpt-4o-mini"
    key = next(
        (k for k in sorted(MODEL_PRICING, key=len, reverse=True) if model.startswith(k)), None
    )
    if key is None:
        return 0.0
    inp, out = MODEL_PRICING[key]
    return round((prompt_tokens * inp + completion_tokens * out) / 1_000_000, 6)


def usage_from_message(message: Any, model: str | None) -> TokenUsage:
    meta = getattr(message, "usage_metadata", None) or {}
    prompt = int(meta.get("input_tokens", 0))
    completion = int(meta.get("output_tokens", 0))
    return TokenUsage(
        model=model,
        prompt_tokens=prompt,
        completion_tokens=completion,
        cost_usd=estimate_cost(model, prompt, completion),
    )


def configure_tracing(settings: Settings) -> None:
    """Enable LangSmith tracing through LangChain's standard env vars when configured."""
    if settings.langsmith_tracing and settings.langsmith_api_key:
        os.environ["LANGSMITH_TRACING"] = "true"
        os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key
        os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
    else:
        os.environ["LANGSMITH_TRACING"] = "false"


def get_chat_model(settings: Settings) -> BaseChatModel | None:
    """Return the configured chat model, or None when no provider is configured."""
    if not settings.llm_enabled:
        return None
    if settings.llm_provider == "openai":
        from langchain_openai import ChatOpenAI
        from pydantic import SecretStr

        return ChatOpenAI(
            model=settings.llm_model,
            api_key=SecretStr(settings.openai_api_key or ""),
            base_url=settings.openai_base_url,
            temperature=0,
            timeout=settings.llm_timeout_seconds,
            max_retries=2,
        )
    return None
