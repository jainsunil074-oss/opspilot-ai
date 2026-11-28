"""Agent 1 - Log Reader / Classifier.

Pipeline: deterministic parse -> group duplicates -> rule-based category/severity ->
optional LLM refinement of groups the rules could not categorise -> ranked structured output.
"""

from __future__ import annotations

from collections import Counter
from typing import Protocol

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from backend.agents.base import AgentError
from backend.core.llm import usage_from_message
from backend.core.logging import get_logger
from backend.prompts import log_reader as prompt
from backend.schemas.agents import LogReaderInput, LogReaderOutput, TokenUsage
from backend.schemas.common import AgentName, IssueCategory, LogLevel, Severity
from backend.schemas.logs import ClassifiedIssue, LogEntry, ParseStats
from backend.tools.log_classifier import (
    SeverityClassifier,
    group_entries,
    incident_severity,
    rank_issues,
)
from backend.tools.log_parser import LogParser

logger = get_logger(__name__)

_AMBIGUOUS = {IssueCategory.APPLICATION_ERROR, IssueCategory.UNKNOWN}


class LLMIssueClassification(BaseModel):
    index: int = Field(ge=0)
    category: IssueCategory
    severity: Severity
    rationale: str = Field(max_length=600)


class LLMClassificationBatch(BaseModel):
    classifications: list[LLMIssueClassification]


class SemanticClassifier(Protocol):
    def classify(
        self, issues: list[ClassifiedIssue]
    ) -> tuple[LLMClassificationBatch, TokenUsage]: ...


class LangChainSemanticClassifier:
    """Structured-output LLM classification through any LangChain chat model."""

    def __init__(self, chat_model: BaseChatModel, model_name: str | None = None) -> None:
        self._structured = chat_model.with_structured_output(
            LLMClassificationBatch, include_raw=True
        )
        self._model_name = model_name

    def classify(self, issues: list[ClassifiedIssue]) -> tuple[LLMClassificationBatch, TokenUsage]:
        result = self._structured.invoke(
            [SystemMessage(prompt.SYSTEM_PROMPT), HumanMessage(prompt.build_user_prompt(issues))]
        )
        assert isinstance(result, dict)
        usage = usage_from_message(result.get("raw"), self._model_name)
        if result.get("parsing_error") or result.get("parsed") is None:
            raise AgentError(
                f"LLM returned unparseable output: {result.get('parsing_error')}", retryable=True
            )
        parsed = result["parsed"]
        assert isinstance(parsed, LLMClassificationBatch)
        return parsed, usage


class LogReaderAgent:
    name = AgentName.LOG_READER

    def __init__(
        self,
        *,
        parser: LogParser,
        classifier: SeverityClassifier,
        semantic: SemanticClassifier | None = None,
        max_llm_issues: int = 15,
    ) -> None:
        self.parser = parser
        self.classifier = classifier
        self.semantic = semantic
        self.max_llm_issues = max_llm_issues

    # ------------------------------------------------------------------ public
    def run(self, data: LogReaderInput) -> LogReaderOutput:
        entries, stats = self._parse_all(data)
        if not entries:
            raise AgentError("No log entries could be parsed from the uploaded file(s)")

        warnings: list[str] = []
        if stats.truncated:
            warnings.append(f"Input truncated to {self.parser.max_entries} entries")
        issues = self.classifier.classify_all(group_entries(entries))
        usage = TokenUsage()
        issues, usage = self._refine_with_llm(issues, warnings)
        issues = rank_issues(issues)

        level_counts = Counter(e.level for e in entries)
        occurrences: Counter[str] = Counter()
        for issue in issues:
            if issue.service:
                occurrences[issue.service] += issue.count
        services = [s for s, _ in occurrences.most_common()]
        if not services:
            services = [
                s for s, _ in Counter(e.service for e in entries if e.service).most_common(10)
            ]
        severity = incident_severity(issues)
        primary = issues[0].category if issues else IssueCategory.UNKNOWN
        return LogReaderOutput(
            entries=entries,
            parse_stats=stats,
            level_counts={lvl: level_counts.get(lvl, 0) for lvl in LogLevel},
            services=services,
            issues=issues,
            severity=severity,
            primary_category=primary,
            summary=self._summarize(entries, issues, services, data),
            warnings=warnings,
            usage=usage,
        )

    def summarize_input(self, data: LogReaderInput) -> dict[str, object]:
        return {
            "files": [f.filename for f in data.files],
            "total_bytes": sum(len(f.content) for f in data.files),
            "llm_enabled": self.semantic is not None,
        }

    def summarize_output(self, result: LogReaderOutput) -> dict[str, object]:
        return {
            "entries": len(result.entries),
            "issues": len(result.issues),
            "severity": result.severity.value,
            "primary_category": result.primary_category.value,
            "services": result.services[:10],
            "llm_classified": sum(1 for i in result.issues if i.classification_source == "llm"),
            "warnings": result.warnings,
        }

    # ------------------------------------------------------------------ internals
    def _parse_all(self, data: LogReaderInput) -> tuple[list[LogEntry], ParseStats]:
        all_entries: list[LogEntry] = []
        merged = ParseStats(detected_format="")
        formats: list[str] = []
        for file in data.files:
            entries, stats = self.parser.parse(
                file.content, file.file_format, source_file=file.filename
            )
            all_entries.extend(entries)
            merged.total_lines += stats.total_lines
            merged.multiline_merged += stats.multiline_merged
            merged.skipped_lines += stats.skipped_lines
            merged.truncated = merged.truncated or stats.truncated
            formats.append(stats.detected_format)
        if len(all_entries) > self.parser.max_entries:
            all_entries = all_entries[: self.parser.max_entries]
            merged.truncated = True
        merged.parsed_entries = len(all_entries)
        merged.detected_format = ",".join(sorted(set(formats)))
        return all_entries, merged

    def _refine_with_llm(
        self, issues: list[ClassifiedIssue], warnings: list[str]
    ) -> tuple[list[ClassifiedIssue], TokenUsage]:
        ambiguous_idx = [
            i
            for i, issue in enumerate(issues)
            if issue.category in _AMBIGUOUS and issue.level in (LogLevel.ERROR, LogLevel.FATAL)
        ][: self.max_llm_issues]
        if not self.semantic or not ambiguous_idx:
            return issues, TokenUsage()
        subset = [issues[i] for i in ambiguous_idx]
        try:
            batch, usage = self.semantic.classify(subset)
        except Exception as exc:  # LLM failure must never break deterministic results
            logger.warning("log_reader_llm_failed", extra={"error": str(exc)[:300]})
            warnings.append(
                f"LLM classification unavailable, rule-based results kept: {type(exc).__name__}"
            )
            return issues, TokenUsage()

        refined = list(issues)
        for item in batch.classifications:
            if item.index >= len(subset):
                continue  # ignore hallucinated indexes
            target = ambiguous_idx[item.index]
            original = refined[target]
            # FATAL is always at least HIGH regardless of the model's opinion.
            floor = Severity.HIGH if original.level is LogLevel.FATAL else Severity.LOW
            refined[target] = original.model_copy(
                update={
                    "category": item.category,
                    "severity": Severity.max(item.severity, floor),
                    "classification_source": "llm",
                    "rationale": f"LLM: {item.rationale} (rules: {original.rationale})",
                }
            )
        return refined, usage

    @staticmethod
    def _summarize(
        entries: list[LogEntry],
        issues: list[ClassifiedIssue],
        services: list[str],
        data: LogReaderInput,
    ) -> str:
        counts = Counter(e.level for e in entries)
        errors = counts[LogLevel.ERROR] + counts[LogLevel.FATAL]
        parts = [
            f"Parsed {len(entries)} log entries from {len(data.files)} file(s): "
            f"{errors} errors, {counts[LogLevel.WARN]} warnings.",
            f"Found {len(issues)} distinct issue group(s)"
            + (f" across {', '.join(services[:5])}." if services else "."),
        ]
        if issues:
            top = issues[0]
            sample = top.sample_messages[0][:160] if top.sample_messages else top.signature
            parts.append(
                f"Top issue: [{top.severity.value}] {top.category.value} in "
                f"{top.service or 'unknown service'} ({top.count}x): {sample}"
            )
        return " ".join(parts)
