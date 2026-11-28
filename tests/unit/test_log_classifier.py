from datetime import UTC, datetime

import pytest

from backend.schemas.common import IssueCategory, LogLevel, Severity
from backend.schemas.logs import IssueGroup, LogEntry
from backend.tools.log_classifier import (
    SeverityClassifier,
    detect_category,
    group_entries,
    incident_severity,
    message_signature,
    rank_issues,
)

classifier = SeverityClassifier(["payment", "checkout"], recurring_threshold=3)


def entry(
    msg: str, level: LogLevel = LogLevel.ERROR, service: str | None = "svc", n: int = 1
) -> LogEntry:
    return LogEntry(
        line_number=n,
        level=level,
        service=service,
        message=msg,
        raw=msg,
        timestamp=datetime(2026, 1, 1, 0, 0, n % 60, tzinfo=UTC),
    )


def group(
    msg: str,
    count: int = 1,
    level: LogLevel = LogLevel.ERROR,
    service: str | None = "svc",
    codes: list[str] | None = None,
) -> IssueGroup:
    return IssueGroup(
        signature=message_signature(msg),
        service=service,
        level=level,
        count=count,
        sample_messages=[msg],
        error_codes=codes or [],
    )


def test_signature_normalises_variable_parts() -> None:
    a = message_signature(
        "[svc] timeout after 3000ms host=10.0.0.1:5432 id=550e8400-e29b-41d4-a716-446655440000"
    )
    b = message_signature(
        "[svc] timeout after 2500ms host=10.0.0.9:5432 id=6ba7b810-9dad-11d1-80b4-00c04fd430c8"
    )
    assert a == b
    assert "<ip>" in a and "<uuid>" in a and "<n>ms" in a


def test_signature_ignores_trace_ids_and_pod_hashes() -> None:
    a = message_signature("pod/api-6c8d9f7b4d-q8z2m died trace_id=abc12345")
    b = message_signature("pod/api-7d9f8b6c5d-x2k4p died trace_id=def67890")
    assert a == b


def test_grouping_collapses_duplicates_and_skips_info() -> None:
    entries = [entry(f"DB connection timeout after {i}ms", n=i) for i in range(1, 6)]
    entries.append(entry("all fine", level=LogLevel.INFO))
    entries.append(entry("heartbeat", level=LogLevel.UNKNOWN))
    groups = group_entries(entries)
    assert len(groups) == 1
    assert groups[0].count == 5
    assert groups[0].first_seen < groups[0].last_seen  # type: ignore[operator]
    assert groups[0].line_numbers == [1, 2, 3, 4, 5]


def test_unknown_level_kept_when_it_matches_failure_pattern() -> None:
    groups = group_entries(
        [entry("Back-off restarting failed container x", level=LogLevel.UNKNOWN)]
    )
    assert len(groups) == 1


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("Database connection timeout after 3000ms", IssueCategory.DATABASE_CONNECTION),
        ("HikariPool-1 - Connection pool exhausted", IssueCategory.DATABASE_CONNECTION),
        ("POST /pay returned HTTP_500", IssueCategory.HTTP_5XX),
        ("upstream returned 502 Bad Gateway", IssueCategory.HTTP_5XX),
        ("Memory utilization at 96.8% of limit", IssueCategory.MEMORY_PRESSURE),
        ("java.lang.OutOfMemoryError: Java heap space", IssueCategory.MEMORY_PRESSURE),
        ("Failed password for invalid user admin", IssueCategory.AUTH_FAILURE),
        ("pod status=CrashLoopBackOff", IssueCategory.K8S_POD_CRASH),
        ("dial tcp 10.0.0.1:5672: connect: no route to host", IssueCategory.NETWORK),
        ("write failed: no space left on device", IssueCategory.DISK),
        ("rpc deadline exceeded", IssueCategory.TIMEOUT),
        ("something odd happened", None),
    ],
)
def test_category_detection(text: str, category: IssueCategory | None) -> None:
    assert detect_category(text) == category


def test_db_failures_escalate_to_critical() -> None:
    issue = classifier.classify(group("Database connection timeout after 3000ms", count=5))
    assert issue.severity is Severity.CRITICAL
    assert "sustained database" in issue.rationale


def test_single_db_error_is_high() -> None:
    assert classifier.classify(group("Database connection refused")).severity is Severity.HIGH


def test_5xx_on_critical_service_escalates_only_for_critical_services() -> None:
    critical = classifier.classify(
        group("charge failed", count=3, service="payment-api", codes=["HTTP_500"])
    )
    normal = classifier.classify(
        group("render failed", count=3, service="blog", codes=["HTTP_500"])
    )
    assert critical.category is IssueCategory.HTTP_5XX
    assert critical.severity is Severity.CRITICAL
    assert normal.severity is Severity.HIGH


def test_warn_level_downgrades() -> None:
    issue = classifier.classify(group("Memory utilization at 95.4%", level=LogLevel.WARN))
    assert issue.severity is Severity.MEDIUM


def test_memory_above_98_is_critical() -> None:
    assert classifier.classify(group("Memory utilization at 98.6%")).severity is Severity.CRITICAL


def test_fatal_is_always_critical() -> None:
    assert classifier.classify(group("weird", level=LogLevel.FATAL)).severity is Severity.CRITICAL


def test_unmatched_error_is_application_error_medium() -> None:
    issue = classifier.classify(group("Unhandled thing in module X"))
    assert issue.category is IssueCategory.APPLICATION_ERROR
    assert issue.severity is Severity.MEDIUM


def test_related_groups_are_correlated_for_brute_force_detection() -> None:
    groups = [
        group(f"Failed password for invalid user u{i}x", count=2, service="sshd") for i in range(6)
    ]
    issues = classifier.classify_all(groups)
    assert all(i.related_count == 12 for i in issues)
    assert all(i.severity is Severity.HIGH for i in issues)
    # Each group alone would be MEDIUM.
    assert classifier.classify(groups[0]).severity is Severity.MEDIUM


def test_recurring_flag() -> None:
    assert classifier.classify(group("Database connection refused", count=3)).is_recurring
    assert not classifier.classify(group("Database connection refused", count=2)).is_recurring


def test_ranking_and_incident_severity() -> None:
    issues = classifier.classify_all(
        [
            group("Memory utilization at 95.4%", level=LogLevel.WARN),
            group("pod status=CrashLoopBackOff"),
            group("Container x terminated: exit code 1", level=LogLevel.WARN, count=4),
        ]
    )
    ranked = rank_issues(issues)
    assert ranked[0].category is IssueCategory.K8S_POD_CRASH
    assert ranked[0].level is LogLevel.ERROR  # error outranks warn at equal severity
    assert incident_severity(issues) is Severity.CRITICAL
    assert incident_severity([]) is Severity.LOW
