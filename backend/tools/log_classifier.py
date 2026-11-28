"""Deterministic grouping of log entries and rule-based category/severity classification."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from backend.schemas.common import IssueCategory, LogLevel, Severity
from backend.schemas.logs import ClassifiedIssue, IssueGroup, LogEntry

# ------------------------------------------------------------------ signatures
_NORMALIZERS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I),
        "<uuid>",
    ),
    (
        re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"),
        "<ts>",
    ),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), "<ip>"),
    (
        re.compile(
            r"((?:trace|request|span|correlation)[_-]?id[\"']?\s*[=:]\s*[\"']?)[\w-]+", re.I
        ),
        r"\1<id>",
    ),
    (re.compile(r"\b([a-z][a-z0-9-]*?)-[a-z0-9]{8,10}-[a-z0-9]{5}\b"), r"\1-<pod>"),
    (re.compile(r"\b[0-9a-f]{8,}\b", re.I), "<hex>"),
    (re.compile(r"\"[^\"]{1,200}\"|'[^']{1,200}'"), "<str>"),
    (re.compile(r"(?<![A-Za-z<])\d+(?:\.\d+)?"), "<n>"),  # also "2400ms", "97.5%"
    (re.compile(r"\s+"), " "),
)
_SERVICE_PREFIX_RE = re.compile(r"^\[[^\]]{1,64}\]\s*")


def message_signature(message: str) -> str:
    first_line = message.split("\n", 1)[0]
    text = _SERVICE_PREFIX_RE.sub("", first_line)
    for pattern, replacement in _NORMALIZERS:
        text = pattern.sub(replacement, text)
    return text.strip()[:300]


# ------------------------------------------------------------------ category rules
@dataclass(frozen=True)
class CategoryRule:
    category: IssueCategory
    base: Severity
    patterns: tuple[re.Pattern[str], ...]


def _rx(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(p, re.IGNORECASE) for p in patterns)


# Order matters: the first matching rule wins (most specific first).
CATEGORY_RULES: tuple[CategoryRule, ...] = (
    CategoryRule(
        IssueCategory.K8S_POD_CRASH,
        Severity.HIGH,
        _rx(
            r"CrashLoopBackOff",
            r"OOMKilled",
            r"back-?off restarting failed container",
            r"ImagePullBackOff|ErrImagePull",
            r"liveness probe failed",
            r"readiness probe failed",
            r"container .{0,60}terminated",
            r"pod .{0,60}(evicted|crash)",
        ),
    ),
    CategoryRule(
        IssueCategory.MEMORY_PRESSURE,
        Severity.HIGH,
        _rx(
            r"memory.{0,30}?(9[5-9]|100)(\.\d+)?\s*%",
            r"out ?of ?memory",
            r"OutOfMemoryError",
            r"heap (space|exhausted)",
            r"memory pressure",
            r"\bMemoryError\b",
            r"GC overhead limit",
            r"oom[- ]?kill",
        ),
    ),
    CategoryRule(
        IssueCategory.DATABASE_CONNECTION,
        Severity.HIGH,
        _rx(
            r"(database|\bdb\b|postgres|mysql|mongo|redis|jdbc|hikari).{0,60}"
            r"(connect|timeout|timed out|refused|unavailable|pool)",
            r"(connection|connect).{0,40}(database|\bdb\b|postgres|mysql|pool)",
            r"too many connections",
            r"connection pool (exhausted|timeout)",
            r"SQLSTATE",
            r"\bORA-\d{5}\b",
            r"could not connect to server",
            r"deadlock detected",
        ),
    ),
    CategoryRule(
        IssueCategory.HTTP_5XX,
        Severity.HIGH,
        _rx(
            r"\bHTTP_5\d{2}\b",
            r"\bHTTP/?\d?\.?\d?\"?\s5\d{2}\b",
            r"status(_code)?[=: ]+5\d{2}\b",
            r"internal server error",
            r"bad gateway",
            r"service unavailable",
            r"gateway timeout",
        ),
    ),
    CategoryRule(
        IssueCategory.AUTH_FAILURE,
        Severity.MEDIUM,
        _rx(
            r"authentication (failed|failure|error)",
            r"invalid (credentials|password|token|api key)",
            r"unauthori[sz]ed",
            r"\bHTTP_40[13]\b",
            r"login failed",
            r"failed password",
            r"access denied",
            r"(token|session) (expired|revoked)",
            r"permission denied",
            r"failed login",
            r"account locked",
        ),
    ),
    CategoryRule(
        IssueCategory.NETWORK,
        Severity.HIGH,
        _rx(
            r"\bE(CONNREFUSED|CONNRESET|HOSTUNREACH|NETUNREACH|AI_AGAIN|TIMEDOUT)\b",
            r"network (is )?unreachable",
            r"no route to host",
            r"connection (reset|refused)",
            r"(dns|name) (resolution|lookup) (failed|error)",
            r"could not resolve host",
            r"packet loss",
            r"i/o timeout",
            r"upstream connect error",
            r"tls handshake",
            r"broken pipe",
            r"temporary failure in name resolution",
        ),
    ),
    CategoryRule(
        IssueCategory.DISK,
        Severity.HIGH,
        _rx(
            r"no space left on device",
            r"\bENOSPC\b",
            r"disk (usage|full|pressure)",
            r"filesystem .{0,20}(full|read-only)",
        ),
    ),
    CategoryRule(
        IssueCategory.TIMEOUT,
        Severity.MEDIUM,
        _rx(
            r"timed? ?out",
            r"deadline exceeded",
            r"\bHTTP_504\b",
        ),
    ),
)

_APP_ERROR_RE = re.compile(r"(exception|error|traceback|panic|failed)", re.IGNORECASE)
_MEMORY_PCT_RE = re.compile(r"memory.{0,30}?(\d{2,3}(?:\.\d+)?)\s*%", re.IGNORECASE)
_POOL_EXHAUSTED_RE = re.compile(r"pool (exhausted|timeout)|too many connections", re.IGNORECASE)


def detect_category(text: str) -> IssueCategory | None:
    for rule in CATEGORY_RULES:
        if any(p.search(text) for p in rule.patterns):
            return rule.category
    return None


_BASE: dict[IssueCategory, Severity] = {r.category: r.base for r in CATEGORY_RULES}


# ------------------------------------------------------------------ grouping
_ISSUE_LEVELS = {LogLevel.FATAL, LogLevel.ERROR, LogLevel.WARN}
_MAX_SAMPLES = 5
_MAX_REFS = 50


def group_entries(entries: list[LogEntry]) -> list[IssueGroup]:
    """Collapse duplicate/related entries by (service, level, normalized signature)."""
    buckets: dict[tuple[str | None, LogLevel, str], list[LogEntry]] = defaultdict(list)
    for entry in entries:
        if entry.level in (LogLevel.INFO, LogLevel.DEBUG):
            continue
        # UNKNOWN-level lines only count when they match a known failure pattern.
        if entry.level not in _ISSUE_LEVELS and (
            detect_category(f"{entry.message} {entry.error_code or ''}") is None
        ):
            continue
        buckets[(entry.service, entry.level, message_signature(entry.message))].append(entry)

    groups: list[IssueGroup] = []
    for (service, level, signature), members in buckets.items():
        stamps = [e.timestamp for e in members if e.timestamp]
        codes = [e.error_code for e in members if e.error_code]
        all_codes = list(
            dict.fromkeys(
                c for e in members for c in (e.error_code, e.attributes.get("http_status")) if c
            )
        )
        samples: list[str] = []
        for e in members:
            first = e.message.split("\n", 1)[0][:500]
            if first not in samples:
                samples.append(first)
            if len(samples) >= _MAX_SAMPLES:
                break
        groups.append(
            IssueGroup(
                signature=signature or "<empty>",
                service=service,
                level=level,
                error_code=max(set(codes), key=codes.count) if codes else None,
                error_codes=[str(c) for c in all_codes][:20],
                count=len(members),
                first_seen=min(stamps) if stamps else None,
                last_seen=max(stamps) if stamps else None,
                sample_messages=samples,
                line_numbers=[e.line_number for e in members][:_MAX_REFS],
                trace_ids=list(dict.fromkeys(e.trace_id for e in members if e.trace_id))[
                    :_MAX_REFS
                ],
            )
        )
    return groups


# ------------------------------------------------------------------ severity
class SeverityClassifier:
    """Rule-based category + severity. Escalation rules are explicit and explainable."""

    def __init__(self, critical_services: list[str], recurring_threshold: int = 3) -> None:
        self.critical_services = [s.lower() for s in critical_services]
        self.recurring_threshold = recurring_threshold

    def _is_critical_service(self, service: str | None) -> bool:
        return bool(service) and any(cs in service.lower() for cs in self.critical_services)  # type: ignore[union-attr]

    def classify_all(self, groups: list[IssueGroup]) -> list[ClassifiedIssue]:
        """Classify groups, correlating related groups (same service + category) for escalation.

        e.g. brute-force attempts against different usernames form separate signature groups,
        but together they cross the threshold that indicates an attack.
        """
        categories = [self.categorize(g) for g in groups]
        related: Counter[tuple[str | None, IssueCategory | None]] = Counter()
        for group, category in zip(groups, categories, strict=True):
            related[(group.service, category)] += group.count
        return [
            self.classify(g, category=c, related_count=related[(g.service, c)])
            for g, c in zip(groups, categories, strict=True)
        ]

    @staticmethod
    def _text(group: IssueGroup) -> str:
        return " ".join(
            [*group.sample_messages, *group.error_codes, group.error_code or "", group.signature]
        )

    def categorize(self, group: IssueGroup) -> IssueCategory | None:
        return detect_category(self._text(group))

    def classify(
        self,
        group: IssueGroup,
        *,
        category: IssueCategory | None = None,
        related_count: int | None = None,
    ) -> ClassifiedIssue:
        text = self._text(group)
        category = category or detect_category(text)
        related_count = max(related_count or 0, group.count)
        reasons: list[str] = []
        if category is None:
            category = (
                IssueCategory.APPLICATION_ERROR
                if group.level in (LogLevel.FATAL, LogLevel.ERROR) or _APP_ERROR_RE.search(text)
                else IssueCategory.UNKNOWN
            )
            severity = (
                Severity.MEDIUM if category is IssueCategory.APPLICATION_ERROR else Severity.LOW
            )
            reasons.append(f"no specific rule matched; categorized as {category.value}")
        else:
            severity = _BASE[category]
            reasons.append(f"matched {category.value} rules (base {severity.value})")

        if group.level is LogLevel.WARN:
            severity = severity.bump(-1)
            reasons.append("WARN level: downgraded one step")

        severity = self._escalate(group, category, text, severity, related_count, reasons)
        recurring = group.count >= self.recurring_threshold
        if recurring:
            reasons.append(f"recurring: {group.count} occurrences")
        if related_count > group.count:
            reasons.append(f"correlated with related groups: {related_count} occurrences in total")

        return ClassifiedIssue(
            **group.model_dump(),
            category=category,
            severity=severity,
            is_recurring=recurring,
            related_count=related_count,
            classification_source="rule",
            rationale="; ".join(reasons),
        )

    def _escalate(
        self,
        group: IssueGroup,
        category: IssueCategory,
        text: str,
        severity: Severity,
        related: int,
        reasons: list[str],
    ) -> Severity:
        def to(target: Severity, why: str) -> Severity:
            if target.rank > severity.rank:
                reasons.append(why)
                return target
            return severity

        if group.level is LogLevel.FATAL:
            severity = to(Severity.CRITICAL, "FATAL level")
        if category is IssueCategory.K8S_POD_CRASH and (
            re.search(r"CrashLoopBackOff|OOMKilled", text, re.I)
            or related >= self.recurring_threshold
        ):
            severity = to(Severity.CRITICAL, "pod in crash loop / OOMKilled / repeated restarts")
        if category is IssueCategory.DATABASE_CONNECTION and (
            related >= 5 or _POOL_EXHAUSTED_RE.search(text)
        ):
            severity = to(Severity.CRITICAL, "sustained database connectivity failure")
        if (
            category is IssueCategory.HTTP_5XX
            and self._is_critical_service(group.service)
            and related >= 3
        ):
            severity = to(
                Severity.CRITICAL, f"repeated 5xx on business-critical service {group.service}"
            )
        if category is IssueCategory.MEMORY_PRESSURE:
            pcts = [float(m) for m in _MEMORY_PCT_RE.findall(text)]
            if (pcts and max(pcts) >= 98) or re.search(
                r"out ?of ?memory|OutOfMemoryError", text, re.I
            ):
                severity = to(Severity.CRITICAL, "memory exhausted (>=98% or OOM)")
        if category is IssueCategory.AUTH_FAILURE and related >= 10:
            severity = to(Severity.HIGH, f"{related} auth failures: possible brute force")
        if category is IssueCategory.NETWORK and related >= 10:
            severity = to(Severity.CRITICAL, "widespread network failures")
        return severity


def incident_severity(issues: list[ClassifiedIssue]) -> Severity:
    return Severity.max(*(i.severity for i in issues)) if issues else Severity.LOW


_LEVEL_RANK = {LogLevel.FATAL: 3, LogLevel.ERROR: 2, LogLevel.WARN: 1}


def rank_issues(issues: list[ClassifiedIssue]) -> list[ClassifiedIssue]:
    """Most severe first; at equal severity errors outrank warnings, then frequency."""
    return sorted(
        issues,
        key=lambda i: (i.severity.rank, _LEVEL_RANK.get(i.level, 0), i.related_count, i.count),
        reverse=True,
    )
