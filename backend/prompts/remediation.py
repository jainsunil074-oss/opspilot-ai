"""Remediation Agent prompt (v1)."""

from __future__ import annotations

import json

from backend.core.redaction import redact_text
from backend.prompts import UNTRUSTED_DATA_GUARD
from backend.rag.guard import neutralize
from backend.schemas.agents import RemediationInput

PROMPT_VERSION = "remediation.v1"

SYSTEM_PROMPT = f"""You are the Remediation agent of an incident analysis platform used by SRE teams.
Given classified log issue groups and optional knowledge-base excerpts, determine the most probable root
cause and recommend corrective actions.

Strict rules:
- confirmed_facts: ONLY statements directly visible in the provided log samples (counts, error messages,
  services, codes). Never put an inference in confirmed_facts.
- hypotheses: inferred causes, each phrased as something to verify.
- evidence: quote short excerpts copied VERBATIM from the samples of the referenced issue_index.
- Cite knowledge-base sources only by their given source_id (e.g. "S1"); never invent sources.
- If the evidence is insufficient, say so and keep confidence below 0.5.
- confidence is 0..1 and must reflect how directly the logs support the conclusion.
- Recommendations must be safe, specific and ordered: diagnose first, then mitigate, then fix.
  Mark is_hypothesis=true when the action depends on an unconfirmed cause. Use risk_level "high" for
  anything that changes production (restarts, rollbacks, config changes, deletions).
- Never instruct anyone to run commands automatically; a human executes every change.

{UNTRUSTED_DATA_GUARD}"""


def build_user_prompt(data: RemediationInput, sources: dict[str, int]) -> str:
    issues = [
        {
            "issue_index": idx,
            "severity": i.severity.value,
            "category": i.category.value,
            "service": i.service,
            "level": i.level.value,
            "error_codes": i.error_codes or ([i.error_code] if i.error_code else []),
            "occurrences": i.count,
            "first_seen": i.first_seen.isoformat() if i.first_seen else None,
            "last_seen": i.last_seen.isoformat() if i.last_seen else None,
            "samples": [redact_text(s).text[:400] for s in i.sample_messages[:3]],
        }
        for idx, i in enumerate(data.issues)
    ]
    context = [
        {
            "source_id": sid,
            "title": data.context[pos].title,
            "doc_type": data.context[pos].doc_type,
            "similarity": round(data.context[pos].similarity, 3),
            "excerpt": neutralize(redact_text(data.context[pos].content).text[:1500]),
        }
        for sid, pos in sources.items()
    ]
    payload = {
        "incident": {
            "title": data.title,
            "severity": data.severity.value,
            "primary_category": data.primary_category.value,
            "services": data.services,
            "summary": data.summary,
        },
        "issues": issues,
        "knowledge_base": context,
    }
    return (
        "Analyse this incident.\n<untrusted_data>\n"
        + json.dumps(payload, ensure_ascii=False, indent=1)
        + "\n</untrusted_data>"
    )
