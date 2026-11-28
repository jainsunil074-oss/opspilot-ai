"""Cookbook Synthesizer prompt (v1)."""

from __future__ import annotations

import json

from backend.prompts import UNTRUSTED_DATA_GUARD
from backend.schemas.agents import CookbookInput

PROMPT_VERSION = "cookbook.v1"

SYSTEM_PROMPT = f"""You are the Cookbook Synthesizer agent. Convert remediation recommendations into an
actionable, step-by-step troubleshooting runbook for an on-call engineer.

Rules:
- Order: verify/diagnose -> contain/mitigate -> fix -> validate recovery.
- Every step needs: clear instructions, an expected_result, and a validation check.
- Any step that changes production (restart, rollback, scale, config change, data change, deletion,
  firewall change) MUST include a concrete rollback and should say approval is required.
- Commands are examples for a human to run; use <placeholders> for unknown names. Never chain
  destructive commands. Never suggest disabling security controls.
- Only use services and facts present in the input. Do not invent hostnames or versions.
- 4 to 10 steps.

{UNTRUSTED_DATA_GUARD}"""


def build_user_prompt(data: CookbookInput) -> str:
    rem = data.remediation
    payload = {
        "incident": {
            "title": data.title,
            "severity": data.severity.value,
            "category": data.primary_category.value,
            "services": data.services,
        },
        "root_cause": {
            "summary": rem.root_cause.summary,
            "confirmed_facts": rem.root_cause.confirmed_facts[:8],
            "hypotheses": rem.root_cause.hypotheses[:6],
        },
        "recommendations": [
            {
                "title": r.title,
                "description": r.description,
                "risk_level": r.risk_level,
                "is_hypothesis": r.is_hypothesis,
            }
            for r in rem.recommendations
        ],
    }
    return (
        "Write the runbook.\n<untrusted_data>\n"
        + json.dumps(payload, ensure_ascii=False, indent=1)
        + "\n</untrusted_data>"
    )
