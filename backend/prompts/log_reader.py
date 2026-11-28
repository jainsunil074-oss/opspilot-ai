"""Prompt for the Log Reader Agent's semantic classification step (v1).

Only issue groups that deterministic rules could not categorise are sent to the LLM.
"""

from __future__ import annotations

import json

from backend.core.redaction import redact_text
from backend.prompts import UNTRUSTED_DATA_GUARD
from backend.schemas.common import IssueCategory, Severity
from backend.schemas.logs import ClassifiedIssue

PROMPT_VERSION = "log_reader.v1"

SYSTEM_PROMPT = f"""You are the Log Reader / Classifier agent of an incident analysis platform for SRE teams.
You receive groups of log lines that deterministic rules could not categorise.
For each group, choose exactly one category and one severity.

Categories: {", ".join(c.value for c in IssueCategory)}
Severities:
- CRITICAL: outage or data loss on a user-facing or business-critical path; immediate action.
- HIGH: significant degradation or failure likely to escalate.
- MEDIUM: isolated errors with limited impact.
- LOW: noise, warnings, or informational anomalies.

Rules:
- Base every decision only on the provided log text. Do not invent services, causes or metrics.
- If the evidence is insufficient, use category "unknown" and say so in the rationale.
- Keep each rationale under 40 words and quote the decisive log fragment.
- Return one classification per group index.

{UNTRUSTED_DATA_GUARD}"""


def build_user_prompt(issues: list[ClassifiedIssue]) -> str:
    payload = [
        {
            "index": idx,
            "service": issue.service,
            "level": issue.level.value,
            "error_code": issue.error_code,
            "occurrences": issue.count,
            "samples": [redact_text(s).text[:400] for s in issue.sample_messages[:3]],
        }
        for idx, issue in enumerate(issues)
    ]
    allowed = [s.value for s in Severity]
    return (
        f"Classify these {len(issues)} log issue groups. Allowed severities: {allowed}.\n"
        f"<untrusted_data>\n{json.dumps(payload, ensure_ascii=False, indent=1)}\n</untrusted_data>"
    )
