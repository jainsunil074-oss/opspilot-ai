"""Detect and redact secrets / sensitive data before storage, logging, or sending to an LLM."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

REDACTED = "[REDACTED]"


@dataclass(frozen=True)
class RedactionRule:
    name: str
    pattern: re.Pattern[str]
    # Index of the capture group holding the secret; 0 = whole match.
    group: int = 0


_RULES: tuple[RedactionRule, ...] = (
    RedactionRule(
        "private_key",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    ),
    RedactionRule("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    RedactionRule("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
    RedactionRule("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    RedactionRule("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b")),
    RedactionRule(
        "jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
    ),
    RedactionRule(
        "bearer_token", re.compile(r"(?i)\b(?:bearer|basic)\s+([A-Za-z0-9._~+/=-]{12,})"), group=1
    ),
    RedactionRule(
        "url_credentials", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@]+:([^\s@/]+)@"), group=1
    ),
    RedactionRule(
        "key_value_secret",
        re.compile(
            r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|apikey|access[_-]?token|"
            r"auth[_-]?token|refresh[_-]?token|client[_-]?secret|private[_-]?key|token)"
            r"[\"']?\s*[:=]\s*[\"']?([^\s\"',;&}]{3,})"
        ),
        group=1,
    ),
    RedactionRule("credit_card", re.compile(r"\b(?:\d[ -]?){13,16}\b"), group=0),
    RedactionRule("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
)


@dataclass
class RedactionResult:
    text: str
    count: int = 0
    by_type: dict[str, int] = field(default_factory=dict)


def _luhn_ok(candidate: str) -> bool:
    digits = [int(c) for c in candidate if c.isdigit()]
    if not 13 <= len(digits) <= 16:
        return False
    checksum = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        checksum += d
    return checksum % 10 == 0


def redact_text(text: str, *, redact_emails: bool = True) -> RedactionResult:
    result = RedactionResult(text=text)
    for rule in _RULES:
        if rule.name == "email" and not redact_emails:
            continue

        def _sub(match: re.Match[str], rule: RedactionRule = rule) -> str:
            secret = match.group(rule.group)
            if not secret or secret == REDACTED:
                return match.group(0)
            if rule.name == "credit_card" and not _luhn_ok(secret):
                return match.group(0)
            result.count += 1
            result.by_type[rule.name] = result.by_type.get(rule.name, 0) + 1
            if rule.group == 0:
                return REDACTED
            start, end = match.span(rule.group)
            offset = match.start()
            whole = match.group(0)
            return whole[: start - offset] + REDACTED + whole[end - offset :]

        result.text = rule.pattern.sub(_sub, result.text)
    return result
