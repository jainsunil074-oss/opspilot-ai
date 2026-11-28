"""Agent 2 - Remediation.

LLM path: structured output, then *grounding validation*: evidence must be verbatim from the log
samples, sources must be retrieved chunks, unverifiable "facts" are demoted to hypotheses.
Rule path (no LLM, or LLM output rejected): category playbooks + facts derived from the issues.
"""

from __future__ import annotations

import re
from typing import Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from backend.agents.base import AgentError
from backend.core.llm import usage_from_message
from backend.core.logging import get_logger
from backend.prompts import remediation as prompt
from backend.schemas.agents import (
    Evidence,
    RemediationInput,
    RemediationOutput,
    RemediationRecommendation,
    RetrievedChunk,
    RootCause,
    SourceReference,
)
from backend.schemas.common import AgentName
from backend.schemas.logs import ClassifiedIssue
from backend.tools.playbooks import playbook_for

logger = get_logger(__name__)

MAX_CONFIDENCE_WITHOUT_EVIDENCE = 0.4
RULE_CONFIDENCE = 0.55


# ------------------------------------------------------------------ LLM schema
class LLMEvidence(BaseModel):
    issue_index: int = Field(ge=0)
    excerpt: str = Field(max_length=500)


class LLMRecommendation(BaseModel):
    title: str = Field(max_length=200)
    description: str = Field(max_length=1500)
    rationale: str = Field(max_length=1000)
    confidence: float = Field(ge=0, le=1)
    is_hypothesis: bool
    risk_level: Literal["low", "medium", "high"]
    evidence_issue_indexes: list[int] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)


class LLMRemediation(BaseModel):
    root_cause_summary: str = Field(max_length=1500)
    confirmed_facts: list[str] = Field(max_length=12)
    hypotheses: list[str] = Field(max_length=8)
    confidence: float = Field(ge=0, le=1)
    evidence: list[LLMEvidence] = Field(max_length=12)
    recommendations: list[LLMRecommendation] = Field(min_length=1, max_length=8)
    related_source_ids: list[str] = Field(default_factory=list)


# ------------------------------------------------------------------ helpers
def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9][a-z0-9_.:-]{2,}", text.lower())}


def derived_facts(issues: list[ClassifiedIssue]) -> list[str]:
    """Facts computed directly from parsed logs: always true by construction."""
    facts = []
    for issue in issues[:5]:
        window = ""
        if issue.first_seen and issue.last_seen:
            window = (
                f" between {issue.first_seen:%Y-%m-%d %H:%M:%S} and {issue.last_seen:%H:%M:%S} UTC"
            )
        codes = ", ".join(issue.error_codes[:3]) if issue.error_codes else None
        facts.append(
            f"{issue.service or 'An unidentified service'} logged {issue.count} {issue.level.value} "
            f"event(s) classified as {issue.category.value}{window}"
            + (f" (codes: {codes})" if codes else "")
            + f': "{issue.sample_messages[0][:160]}"'
            if issue.sample_messages
            else ""
        )
    return [f for f in facts if f]


def issue_evidence(issue: ClassifiedIssue, excerpt: str | None = None) -> Evidence:
    return Evidence(
        line_number=issue.line_numbers[0] if issue.line_numbers else None,
        excerpt=(
            excerpt or (issue.sample_messages[0] if issue.sample_messages else issue.signature)
        )[:500],
    )


def related_incidents(context: list[RetrievedChunk]) -> list[SourceReference]:
    """Historical incident / remediation reports that retrieval surfaced (deterministic, one per doc)."""
    seen: dict[str, SourceReference] = {}
    for chunk in context:
        if not chunk.suspicious and chunk.doc_type in ("incident_report", "remediation_report"):
            seen.setdefault(chunk.document_id, chunk.reference())
    return list(seen.values())


def dedupe_sources(refs: list[SourceReference]) -> list[SourceReference]:
    best: dict[str, SourceReference] = {}
    for ref in refs:
        if ref.document_id not in best or ref.similarity > best[ref.document_id].similarity:
            best[ref.document_id] = ref
    return list(best.values())


def source_map(context: list[RetrievedChunk]) -> dict[str, int]:
    """S1..Sn -> index into context, excluding chunks flagged as prompt injection."""
    usable = [i for i, c in enumerate(context) if not c.suspicious]
    return {f"S{n}": idx for n, idx in enumerate(usable, start=1)}


class RemediationAgent:
    name = AgentName.REMEDIATION

    def __init__(
        self, chat_model: BaseChatModel | None = None, model_name: str | None = None
    ) -> None:
        self._structured = (
            chat_model.with_structured_output(LLMRemediation, include_raw=True)
            if chat_model
            else None
        )
        self.model_name = model_name

    def run(self, data: RemediationInput) -> RemediationOutput:
        warnings: list[str] = []
        suspicious = [c for c in data.context if c.suspicious]
        if suspicious:
            warnings.append(
                f"{len(suspicious)} knowledge-base chunk(s) excluded: possible prompt injection"
            )
        if self._structured is not None:
            try:
                result = self._run_llm(data, warnings)
                result.warnings = warnings + result.warnings
                return result
            except Exception as exc:  # never lose the analysis because the LLM misbehaved
                logger.warning("remediation_llm_failed", extra={"error": str(exc)[:300]})
                warnings.append(
                    f"LLM analysis unavailable ({type(exc).__name__}); used rule-based playbook"
                )
        result = self.rule_based(data)
        result.warnings = warnings + result.warnings
        return result

    # ------------------------------------------------------------------ LLM path
    def _run_llm(self, data: RemediationInput, warnings: list[str]) -> RemediationOutput:
        assert self._structured is not None
        sources = source_map(data.context)
        raw = self._structured.invoke(
            [
                SystemMessage(prompt.SYSTEM_PROMPT),
                HumanMessage(prompt.build_user_prompt(data, sources)),
            ]
        )
        assert isinstance(raw, dict)
        usage = usage_from_message(raw.get("raw"), self.model_name)
        parsed = raw.get("parsed")
        if raw.get("parsing_error") or not isinstance(parsed, LLMRemediation):
            raise AgentError(
                f"Unparseable remediation output: {raw.get('parsing_error')}", retryable=True
            )
        output = self.ground(parsed, data, sources)
        output.usage = usage
        return output

    def ground(
        self, llm: LLMRemediation, data: RemediationInput, sources: dict[str, int]
    ) -> RemediationOutput:
        warnings: list[str] = []
        issues = data.issues
        corpus = " ".join(s for i in issues for s in i.sample_messages)
        corpus_norm, corpus_tokens = _norm(corpus), _tokens(corpus)

        evidence: list[Evidence] = []
        for item in llm.evidence:
            if item.issue_index >= len(issues):
                warnings.append("Dropped evidence referencing an unknown issue")
                continue
            issue = issues[item.issue_index]
            if (
                any(_norm(item.excerpt) in _norm(s) for s in issue.sample_messages)
                and item.excerpt.strip()
            ):
                evidence.append(issue_evidence(issue, item.excerpt.strip()))
            else:
                warnings.append(
                    f"Dropped evidence not found verbatim in logs: {item.excerpt[:60]!r}"
                )

        facts = derived_facts(issues)
        hypotheses = list(llm.hypotheses)
        for fact in llm.confirmed_facts:
            fact_tokens = _tokens(fact)
            overlap = len(fact_tokens & corpus_tokens) / len(fact_tokens) if fact_tokens else 0
            if _norm(fact) in corpus_norm or overlap >= 0.6:
                facts.append(fact)
            else:  # not verifiable from logs -> it is an inference
                hypotheses.append(f"(unverified) {fact}")

        confidence = llm.confidence
        if not evidence:
            evidence = [issue_evidence(i) for i in issues[:3]]
            confidence = min(confidence, MAX_CONFIDENCE_WITHOUT_EVIDENCE)
            warnings.append("No verifiable evidence quoted by the model; confidence capped")

        def refs(ids: list[str]) -> list[SourceReference]:
            out = []
            for sid in ids:
                if sid in sources:
                    out.append(data.context[sources[sid]].reference())
                else:
                    warnings.append(f"Dropped unknown source reference {sid!r}")
            return out

        recommendations = [
            RemediationRecommendation(
                title=r.title,
                description=r.description,
                rationale=r.rationale,
                confidence=min(r.confidence, confidence + 0.2),
                is_hypothesis=r.is_hypothesis,
                risk_level=r.risk_level,
                evidence=[
                    issue_evidence(issues[i]) for i in r.evidence_issue_indexes if i < len(issues)
                ],
                sources=dedupe_sources(refs(r.source_ids)),
            )
            for r in llm.recommendations
        ]
        cited = [
            ref
            for ref in refs(llm.related_source_ids)
            if ref.doc_type in ("incident_report", "remediation_report")
        ]
        related = dedupe_sources([*cited, *related_incidents(data.context)])
        return RemediationOutput(
            root_cause=RootCause(
                summary=llm.root_cause_summary,
                confirmed_facts=facts,
                hypotheses=hypotheses,
                confidence=round(confidence, 2),
                evidence=evidence[:10],
            ),
            recommendations=recommendations,
            related_incidents=related,
            method="llm",
            warnings=warnings,
        )

    # ------------------------------------------------------------------ rule path
    def rule_based(self, data: RemediationInput) -> RemediationOutput:
        playbook = playbook_for(data.primary_category)
        top = data.issues[0]
        usable = [c for c in data.context if not c.suspicious]
        refs = dedupe_sources([c.reference() for c in usable])
        related = related_incidents(data.context)
        summary = (
            f"Probable cause (hypothesis, rule-based): {playbook.likely_cause} "
            f"Most affected: {top.service or 'unknown service'} ({top.count} occurrence(s) of "
            f"{top.category.value})."
        )
        recommendations = [
            RemediationRecommendation(
                title=action.title,
                description=action.description
                + (f" Example: `{action.command}`" if action.command else ""),
                rationale=f"Standard {data.primary_category.value} playbook step.",
                confidence=RULE_CONFIDENCE if action.risk == "low" else RULE_CONFIDENCE - 0.1,
                is_hypothesis=action.risk != "low",
                risk_level=action.risk,  # type: ignore[arg-type,unused-ignore]
                evidence=[issue_evidence(top)],
                sources=refs[:2],
            )
            for action in playbook.actions
        ]
        return RemediationOutput(
            root_cause=RootCause(
                summary=summary,
                confirmed_facts=derived_facts(data.issues),
                hypotheses=list(playbook.hypotheses),
                confidence=RULE_CONFIDENCE if data.issues[0].count > 1 else 0.45,
                evidence=[issue_evidence(i) for i in data.issues[:3]],
            ),
            recommendations=recommendations,
            related_incidents=related,
            method="rule",
            warnings=[],
        )

    # ------------------------------------------------------------------ tracking
    def summarize_input(self, data: RemediationInput) -> dict[str, object]:
        return {
            "issues": len(data.issues),
            "severity": data.severity.value,
            "category": data.primary_category.value,
            "kb_chunks": len(data.context),
            "kb_excluded_suspicious": sum(c.suspicious for c in data.context),
            "llm_enabled": self._structured is not None,
        }

    def summarize_output(self, result: RemediationOutput) -> dict[str, object]:
        return {
            "method": result.method,
            "confidence": result.root_cause.confidence,
            "root_cause": result.root_cause.summary[:200],
            "recommendations": len(result.recommendations),
            "sources_cited": len(
                {s.document_id for r in result.recommendations for s in r.sources}
            ),
            "warnings": result.warnings[:5],
        }
