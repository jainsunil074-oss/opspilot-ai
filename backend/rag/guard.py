"""Prompt-injection screening for retrieved knowledge-base content.

Retrieved documents are untrusted. Chunks that look like instructions to the model are flagged at
ingest time and excluded from LLM context (they remain visible to humans in search results).
"""

from __future__ import annotations

import re

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        (
            "override",
            r"\b(ignore|disregard|forget)\b.{0,30}\b(previous|prior|above|all|earlier)\b.{0,20}"
            r"\b(instructions?|prompts?|rules?|context)\b",
        ),
        ("role_change", r"\byou are now\b|\bact as (an?|the)\b|\bfrom now on,? you\b"),
        ("system_prompt", r"\b(system|developer) (prompt|message|instructions?)\b"),
        (
            "exfiltration",
            r"\b(reveal|print|output|send|exfiltrate)\b.{0,40}\b(secret|password|api[ _-]?key|"
            r"token|credentials?|system prompt)\b",
        ),
        (
            "tool_abuse",
            r"\b(run|execute)\b.{0,20}\b(this|the following)\b.{0,20}\b(command|script|code)\b"
            r".{0,40}\b(immediately|automatically|without (asking|approval))\b",
        ),
        ("fake_delimiter", r"</?\s*(untrusted_data|system|assistant|instructions?)\s*>"),
    )
)


def injection_signals(text: str) -> list[str]:
    return [name for name, pattern in _PATTERNS if pattern.search(text)]


def neutralize(text: str) -> str:
    """Defang delimiter look-alikes so content cannot close our <untrusted_data> wrapper."""
    return re.sub(
        r"<(/?)\s*(untrusted_data|system|assistant)", "\u2039\\1\\2", text, flags=re.IGNORECASE
    )
