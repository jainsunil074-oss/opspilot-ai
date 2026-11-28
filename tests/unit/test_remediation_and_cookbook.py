from typing import Any

import pytest

from backend.agents.cookbook import MISSING_ROLLBACK, CookbookAgent, LLMCookbook, LLMStep
from backend.agents.remediation import (
    LLMEvidence,
    LLMRecommendation,
    LLMRemediation,
    RemediationAgent,
    source_map,
)
from backend.prompts.remediation import build_user_prompt
from backend.schemas.agents import CookbookInput, RemediationInput, RetrievedChunk
from backend.schemas.common import IssueCategory, LogLevel, Severity
from backend.schemas.logs import ClassifiedIssue
from backend.tools.playbooks import danger_reason


def issue(**kw: Any) -> ClassifiedIssue:
    base = dict(
        signature="POST /v1/payments failed: upstream card processor returned invalid response",
        service="payment-api",
        level=LogLevel.ERROR,
        count=5,
        category=IssueCategory.HTTP_5XX,
        severity=Severity.CRITICAL,
        is_recurring=True,
        rationale="r",
        error_codes=["HTTP_500"],
        sample_messages=[
            "POST /v1/payments failed: upstream card processor returned invalid response"
        ],
        line_numbers=[2, 4, 6],
    )
    base.update(kw)
    return ClassifiedIssue(**base)


def chunk(
    doc: str, doc_type: str = "runbook", suspicious: bool = False, sim: float = 0.6
) -> RetrievedChunk:
    return RetrievedChunk(
        document_id=doc,
        title=f"Doc {doc}",
        doc_type=doc_type,
        chunk_index=0,
        content=f"content of {doc}",
        similarity=sim,
        suspicious=suspicious,
    )


def rem_input(context: list[RetrievedChunk] | None = None) -> RemediationInput:
    return RemediationInput(
        incident_id="i1",
        title="Payments failing",
        severity=Severity.CRITICAL,
        primary_category=IssueCategory.HTTP_5XX,
        services=["payment-api"],
        summary="5 errors",
        issues=[issue()],
        context=context or [],
    )


class FakeStructured:
    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        self.messages: Any = None

    def invoke(self, messages: Any) -> dict[str, Any]:
        self.messages = messages
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeChat:
    def __init__(self, result: Any) -> None:
        self.structured = FakeStructured(result)

    def with_structured_output(self, schema: Any, include_raw: bool) -> FakeStructured:
        return self.structured


class Raw:
    usage_metadata = {"input_tokens": 2000, "output_tokens": 500}


def llm_output(**kw: Any) -> LLMRemediation:
    base = dict(
        root_cause_summary="Card processor changed its response format.",
        confirmed_facts=[
            "payment-api returned invalid response from upstream card processor",
            "The database cluster was rebooted at 13:00",
        ],  # not in logs -> demoted
        hypotheses=["PSP API version changed"],
        confidence=0.85,
        evidence=[
            LLMEvidence(issue_index=0, excerpt="upstream card processor returned invalid response"),
            LLMEvidence(issue_index=0, excerpt="this text never appeared"),
            LLMEvidence(issue_index=7, excerpt="bad index"),
        ],
        recommendations=[
            LLMRecommendation(
                title="Pin PSP API version",
                description="Send version header",
                rationale="postmortem",
                confidence=0.99,
                is_hypothesis=True,
                risk_level="high",
                evidence_issue_indexes=[0, 9],
                source_ids=["S1", "S9"],
            )
        ],
        related_source_ids=["S2"],
    )
    base.update(kw)
    return LLMRemediation(**base)


# ------------------------------------------------------------------ remediation
def test_rule_based_remediation_separates_facts_and_hypotheses() -> None:
    out = RemediationAgent().run(rem_input([chunk("pm", "incident_report"), chunk("rb")]))
    assert out.method == "rule"
    assert (
        out.root_cause.confirmed_facts
        and "payment-api logged 5 ERROR" in out.root_cause.confirmed_facts[0]
    )
    assert out.root_cause.hypotheses
    assert "hypothesis" in out.root_cause.summary
    assert [r.title for r in out.related_incidents] == ["Doc pm"]
    assert all(r.evidence for r in out.recommendations)
    assert any(r.risk_level == "high" and r.is_hypothesis for r in out.recommendations)


def test_llm_output_is_grounded() -> None:
    ctx = [chunk("rb"), chunk("pm", "incident_report", sim=0.7)]
    chat = FakeChat({"parsed": llm_output(), "raw": Raw(), "parsing_error": None})
    out = RemediationAgent(chat, "gpt-4o-mini").run(rem_input(ctx))  # type: ignore[arg-type]
    assert out.method == "llm"
    assert [e.excerpt for e in out.root_cause.evidence] == [
        "upstream card processor returned invalid response"
    ]
    assert out.root_cause.evidence[0].line_number == 2
    assert any("rebooted" in h and h.startswith("(unverified)") for h in out.root_cause.hypotheses)
    assert not any("rebooted" in f for f in out.root_cause.confirmed_facts)
    rec = out.recommendations[0]
    assert [s.document_id for s in rec.sources] == ["rb"]  # S9 dropped
    assert rec.confidence <= out.root_cause.confidence + 0.2
    assert len(rec.evidence) == 1  # index 9 dropped
    assert [r.document_id for r in out.related_incidents] == ["pm"]
    assert any("not found verbatim" in w for w in out.warnings)
    assert any("unknown source" in w for w in out.warnings)
    assert out.usage.prompt_tokens == 2000 and out.usage.cost_usd > 0


def test_confidence_capped_without_verifiable_evidence() -> None:
    parsed = llm_output(evidence=[LLMEvidence(issue_index=0, excerpt="made up")], confidence=0.95)
    chat = FakeChat({"parsed": parsed, "raw": Raw(), "parsing_error": None})
    out = RemediationAgent(chat).run(rem_input())  # type: ignore[arg-type]
    assert out.root_cause.confidence <= 0.4
    assert out.root_cause.evidence  # falls back to real log samples


def test_suspicious_chunks_never_reach_the_llm() -> None:
    ctx = [chunk("evil", suspicious=True), chunk("good")]
    assert source_map(ctx) == {"S1": 1}
    prompt = build_user_prompt(rem_input(ctx), source_map(ctx))
    assert "content of good" in prompt and "content of evil" not in prompt
    chat = FakeChat({"parsed": llm_output(), "raw": Raw(), "parsing_error": None})
    out = RemediationAgent(chat).run(rem_input(ctx))  # type: ignore[arg-type]
    assert any("prompt injection" in w for w in out.warnings)


@pytest.mark.parametrize(
    "result", [RuntimeError("llm down"), {"parsed": None, "raw": Raw(), "parsing_error": "x"}]
)
def test_llm_failure_falls_back_to_playbook(result: Any) -> None:
    out = RemediationAgent(FakeChat(result)).run(rem_input())  # type: ignore[arg-type]
    assert out.method == "rule"
    assert any("used rule-based playbook" in w for w in out.warnings)


# ------------------------------------------------------------------ cookbook
def cb_input() -> CookbookInput:
    rem = RemediationAgent().run(rem_input())
    return CookbookInput(
        incident_id="i1",
        title="Payments failing",
        severity=Severity.CRITICAL,
        primary_category=IssueCategory.HTTP_5XX,
        services=["payment-api"],
        remediation=rem,
    )


def test_rule_cookbook_has_required_structure() -> None:
    out = CookbookAgent().run(cb_input())
    assert out.method == "rule" and out.prerequisites
    assert [s.order for s in out.steps] == list(range(1, len(out.steps) + 1))
    assert all(s.expected_result and s.validation for s in out.steps)
    dangerous = [s for s in out.steps if s.is_dangerous]
    assert dangerous and all(s.rollback for s in dangerous)
    assert "payment-api" in (dangerous[0].command or "")
    md = out.markdown
    assert (
        md.startswith("# Runbook")
        and "## Prerequisites" in md
        and "⚠️" in md
        and "**Rollback:**" in md
    )
    assert "never executes" in md


def test_llm_cookbook_danger_flags_cannot_be_suppressed() -> None:
    parsed = LLMCookbook(
        title="Fix payments",
        prerequisites=["kubectl access"],
        steps=[
            LLMStep(
                title="Look at pods",
                instructions="Inspect",
                command="kubectl get pods",
                expected_result="list",
                validation="ok",
            ),
            LLMStep(
                title="Clean up",
                instructions="Remove broken pods",
                command="kubectl delete pod payment-api-x",
                expected_result="gone",
                validation="pods recreated",
            ),
            LLMStep(
                title="Ship",
                instructions="Roll back the payment-api deployment",
                expected_result="old version",
                validation="5xx gone",
                rollback="roll forward",
            ),
        ],
    )
    chat = FakeChat({"parsed": parsed, "raw": Raw(), "parsing_error": None})
    out = CookbookAgent(chat).run(cb_input())  # type: ignore[arg-type]
    assert out.method == "llm"
    flags = [(s.title, s.is_dangerous) for s in out.steps]
    assert flags == [("Look at pods", False), ("Clean up", True), ("Ship", True)]
    assert out.steps[1].rollback == MISSING_ROLLBACK
    assert out.steps[2].rollback == "roll forward"
    assert "kubectl access" in out.prerequisites and len(out.prerequisites) > 1


@pytest.mark.parametrize(
    ("text", "dangerous"),
    [
        ("kubectl get pods -n prod", False),
        ("kubectl delete deployment api", True),
        ("rm -rf /var/lib/data", True),
        ("DROP TABLE orders;", True),
        ("terraform apply", True),
        ("Restart the service", True),
        ("Redeploy with the pinned version", True),
        ("Check the dashboard", False),
        ("psql -c 'select 1'", False),
    ],
)
def test_danger_detection(text: str, dangerous: bool) -> None:
    assert bool(danger_reason(text)) is dangerous
