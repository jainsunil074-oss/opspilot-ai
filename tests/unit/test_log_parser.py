from datetime import UTC, datetime

from backend.schemas.common import LogLevel
from backend.tools.log_parser import (
    LogParser,
    extract_error_code,
    extract_service,
    extract_trace_id,
    parse_text_line,
    service_from_pod,
)

parser = LogParser()


def test_text_line_extracts_all_fields() -> None:
    line = "2026-11-27T09:14:08.004Z ERROR [order-service] DB timeout status=503 trace_id=7f3a9c21e4b04d1a"
    entry = parse_text_line(line, 1)
    assert entry.timestamp == datetime(2026, 11, 27, 9, 14, 8, 4000, tzinfo=UTC)
    assert entry.level is LogLevel.ERROR
    assert entry.service == "order-service"
    assert entry.error_code == "HTTP_503"
    assert entry.trace_id == "7f3a9c21e4b04d1a"
    assert entry.message.startswith("[order-service] DB timeout")


def test_comma_millis_and_space_separator() -> None:
    entry = parse_text_line("2026-11-27 10:00:00,123 WARNING app=billing slow query", 1)
    assert entry.timestamp is not None and entry.timestamp.microsecond == 123000
    assert entry.level is LogLevel.WARN
    assert entry.service == "billing"


def test_syslog_line_service_and_message() -> None:
    entry = parse_text_line(
        "Nov 27 03:11:01 auth-01 sshd[22811]: Failed password for root from 1.2.3.4", 1
    )
    assert entry.service == "sshd"
    assert entry.timestamp is not None and entry.timestamp.month == 11
    assert entry.message.startswith("Failed password")
    assert entry.level is LogLevel.ERROR and entry.attributes["level_inferred"] is True


def test_level_aliases() -> None:
    assert parse_text_line("FATAL boom", 1).level is LogLevel.FATAL
    assert parse_text_line("[CRITICAL] disk", 1).level is LogLevel.FATAL
    assert parse_text_line("level=debug tick", 1).level is LogLevel.DEBUG
    assert parse_text_line("just a heartbeat", 1).level is LogLevel.UNKNOWN


def test_error_code_patterns() -> None:
    assert extract_error_code('HTTP/1.1" 502 bad') == "HTTP_502"
    assert extract_error_code("ORA-12541: TNS no listener") == "ORA-12541"
    assert extract_error_code("connect ECONNREFUSED 10.0.0.1:443") == "ECONNREFUSED"
    assert extract_error_code("Back-off: CrashLoopBackOff") == "CrashLoopBackOff"
    assert extract_error_code("process exited with code 137") == "EXIT_137"
    assert extract_error_code("raised NullPointerException here") == "NullPointerException"
    assert extract_error_code("all good") is None


def test_trace_id_variants() -> None:
    assert extract_trace_id('"traceId": "abc123def456"') == "abc123def456"
    assert extract_trace_id("x-request-id=req-4f2a91c7d3") == "req-4f2a91c7d3"


def test_pod_names_map_to_service() -> None:
    assert service_from_pod("inventory-service-6c8d9f7b4d-q8z2m") == "inventory-service"
    assert extract_service("kubelet pod/payment-api-7d9f8b6c5d-x2k4p restarted") == "payment-api"


def test_multiline_stack_traces_are_merged() -> None:
    content = (
        "2026-11-27T09:14:08Z ERROR [svc] Failed\n"
        "\tat com.a.B.c(B.java:1)\n"
        "\tat com.a.B.d(B.java:2)\n"
        "2026-11-27T09:14:09Z INFO [svc] ok\n"
    )
    entries, stats = parser.parse(content, "log")
    assert len(entries) == 2
    assert stats.multiline_merged == 2
    assert "B.java:2" in entries[0].raw


def test_ndjson_parsing_with_field_aliases() -> None:
    content = (
        '{"@timestamp":"2026-11-27T13:01:10Z","severity":"error","app":"payment-api",'
        '"msg":"charge failed","status_code":500,"error_code":"PSP_FAIL","traceId":"9c1f2e7a5b3d4c68"}\n'
        '{"ts":1764248470,"level":"info","service":"web","message":"ok"}\n'
    )
    entries, stats = parser.parse(content, "json")
    assert stats.detected_format == "json"
    first, second = entries
    assert first.level is LogLevel.ERROR
    assert first.service == "payment-api"
    assert first.error_code == "PSP_FAIL"
    assert first.attributes["http_status"] == "HTTP_500"
    assert first.trace_id == "9c1f2e7a5b3d4c68"
    assert second.timestamp is not None and second.timestamp.year == 2025


def test_json_array_and_wrapped_document() -> None:
    arr, _ = parser.parse(
        '[{"level":"WARN","message":"a"},{"level":"ERROR","message":"b"}]', "json"
    )
    assert [e.level for e in arr] == [LogLevel.WARN, LogLevel.ERROR]
    wrapped, _ = parser.parse('{"logs":[{"level":"error","message":"x"}]}', "json")
    assert len(wrapped) == 1 and wrapped[0].message == "x"


def test_json_extension_with_plain_text_falls_back() -> None:
    entries, stats = parser.parse("2026-11-27T10:00:00Z ERROR plain text in a .log", "log")
    assert stats.detected_format == "text"
    assert entries[0].level is LogLevel.ERROR


def test_csv_parsing() -> None:
    content = (
        "timestamp,level,service,message\n2026-11-27T22:10:00Z,WARN,search,Memory at 95%\n,,,\n"
    )
    entries, stats = parser.parse(content, "csv")
    assert stats.detected_format == "csv"
    assert len(entries) == 1
    assert entries[0].service == "search" and entries[0].line_number == 2
    assert stats.skipped_lines == 1


def test_status_field_non_numeric_is_not_error_code() -> None:
    entries, _ = parser.parse('{"level":"info","status":"Running","message":"pod ok"}', "json")
    assert entries[0].error_code is None


def test_truncation_flag() -> None:
    small = LogParser(max_entries=3)
    entries, stats = small.parse("\n".join(f"ERROR line {i}" for i in range(10)), "txt")
    assert len(entries) == 3 and stats.truncated


def test_all_samples_parse(samples_dir) -> None:  # type: ignore[no-untyped-def]
    for path in samples_dir.iterdir():
        entries, stats = parser.parse(
            path.read_text(), path.suffix.lstrip("."), source_file=path.name
        )
        assert entries, path.name
        assert stats.parsed_entries == len(entries)
        assert all(e.source_file == path.name for e in entries)
