"""Deterministic multi-format log parser (TXT/LOG plain text, JSON / NDJSON, CSV).

No LLM involvement: timestamps, levels, services, error codes and trace IDs are extracted with
explicit rules so results are reproducible and auditable.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from backend.core import safe_json
from backend.schemas.common import LogLevel
from backend.schemas.logs import LogEntry, ParseStats

# ------------------------------------------------------------------ level
_LEVEL_ALIASES: dict[str, LogLevel] = {
    "FATAL": LogLevel.FATAL,
    "CRITICAL": LogLevel.FATAL,
    "CRIT": LogLevel.FATAL,
    "EMERG": LogLevel.FATAL,
    "EMERGENCY": LogLevel.FATAL,
    "ALERT": LogLevel.FATAL,
    "PANIC": LogLevel.FATAL,
    "ERROR": LogLevel.ERROR,
    "ERR": LogLevel.ERROR,
    "SEVERE": LogLevel.ERROR,
    "WARNING": LogLevel.WARN,
    "WARN": LogLevel.WARN,
    "NOTICE": LogLevel.INFO,
    "INFO": LogLevel.INFO,
    "INFORMATION": LogLevel.INFO,
    "DEBUG": LogLevel.DEBUG,
    "TRACE": LogLevel.DEBUG,
    "VERBOSE": LogLevel.DEBUG,
    "NORMAL": LogLevel.INFO,  # kubernetes event type
}
_LEVEL_RE = re.compile(
    r"(?<![\w-])\[?(FATAL|CRITICAL|CRIT|EMERG|ALERT|PANIC|ERROR|ERR|SEVERE|WARNING|WARN|NOTICE|"
    r"INFO|DEBUG|TRACE)\]?(?![\w-])"
)
_LEVEL_KV_RE = re.compile(r"\b(?:level|lvl|severity)[=:]\s*\"?([A-Za-z]+)", re.IGNORECASE)
_K8S_TYPE_RE = re.compile(r"^\s*(?:\S+\s+)?(Warning|Normal)\s+\w+", re.MULTILINE)
_INFER_ERROR_RE = re.compile(
    r"\b(exception|traceback|panic|fatal|failed|failure|error|crash(?:ed)?|refused|"
    r"timed out|unreachable)\b",
    re.IGNORECASE,
)

# ------------------------------------------------------------------ timestamp
_TS_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d{1,9})?(?:\s?Z|\s?[+-]\d{2}:?\d{2})?"
        ),
        "iso",
    ),
    (re.compile(r"\d{2}/[A-Z][a-z]{2}/\d{4}:\d{2}:\d{2}:\d{2}\s[+-]\d{4}"), "clf"),
    (re.compile(r"\b[A-Z][a-z]{2}\s+\d{1,2}\s\d{2}:\d{2}:\d{2}\b"), "syslog"),
)

# ------------------------------------------------------------------ service / codes / trace
_SERVICE_KV_RE = re.compile(
    r"\b(?:service(?:[._]name)?|svc|app|application|component|logger)[=:]\s*\"?([A-Za-z][\w.-]{1,80})",
    re.IGNORECASE,
)
_SERVICE_BRACKET_RE = re.compile(r"\[([a-z][a-z0-9_.-]{1,62})\]")
_SYSLOG_PROGRAM_RE = re.compile(r"^\s*\S+\s+([A-Za-z][\w.-]{1,62})(?:\[\d+\])?:\s")
_POD_RE = re.compile(r"\bpod[/ ]\"?([a-z0-9][a-z0-9-]{1,252})", re.IGNORECASE)
_POD_SUFFIX_RE = re.compile(r"(-[a-z0-9]{8,10})?-[a-z0-9]{5}$")
_GENERIC_BRACKET_WORDS = {"main", "info", "error", "warn", "debug", "thread", "pool", "worker"}

_ERROR_CODE_PATTERNS: tuple[tuple[re.Pattern[str], str | None], ...] = (
    (
        re.compile(
            r"\b(?:error[_-]?code|err[_-]?code|errcode)[\"']?\s*[=:]\s*[\"']?([A-Za-z0-9_.-]{2,40})",
            re.I,
        ),
        None,
    ),
    (
        re.compile(
            r"\b(?:status(?:[_ ]code)?|http[_ ]status)[\"']?\s*[=:]\s*\"?([45]\d{2})\b", re.I
        ),
        "HTTP_{}",
    ),
    (re.compile(r"\bHTTP(?:/\d(?:\.\d)?\"?)?\s+([45]\d{2})\b"), "HTTP_{}"),
    (re.compile(r"\b(ORA-\d{5})\b"), None),
    (re.compile(r"\bSQLSTATE\[?([0-9A-Z]{5})\]?"), "SQLSTATE_{}"),
    (
        re.compile(
            r"\b(E(?:CONNREFUSED|CONNRESET|TIMEDOUT|HOSTUNREACH|NETUNREACH|NOTFOUND|AI_AGAIN|PIPE|NOSPC))\b"
        ),
        None,
    ),
    (re.compile(r"\b(OOMKilled|CrashLoopBackOff|ImagePullBackOff|ErrImagePull|Evicted)\b"), None),
    (re.compile(r"\b(?:exit(?:ed)?(?: with)? code)[:=\s]+(\d{1,3})\b", re.I), "EXIT_{}"),
    (re.compile(r"\b([A-Za-z]+(?:Exception|Error))\b"), None),
)

_TRACE_RE = re.compile(
    r"\b(?:trace[_-]?id|traceid|x-request-id|request[_-]?id|correlation[_-]?id|span[_-]?id)"
    r"[\"']?\s*[=:]\s*[\"']?([A-Za-z0-9-]{8,64})",
    re.IGNORECASE,
)

# ------------------------------------------------------------------ structured field aliases
_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "timestamp": (
        "timestamp",
        "@timestamp",
        "time",
        "ts",
        "datetime",
        "date",
        "eventtime",
        "lastseen",
    ),
    "level": ("level", "severity", "lvl", "loglevel", "log_level", "levelname", "type"),
    "message": ("message", "msg", "log", "text", "event", "description", "reason_message"),
    "service": (
        "service",
        "service_name",
        "servicename",
        "app",
        "application",
        "component",
        "logger",
        "logger_name",
        "source",
        "container",
        "pod",
        "object",
    ),
    "error_code": (
        "error_code",
        "errorcode",
        "code",
        "status",
        "status_code",
        "http_status",
        "reason",
    ),
    "trace_id": (
        "trace_id",
        "traceid",
        "trace",
        "request_id",
        "requestid",
        "correlation_id",
        "x_request_id",
    ),
}

_CONTINUATION_RE = re.compile(r"^(\s+|at\s|Caused by:|Traceback|\.\.\.\s\d+ more|File \")")


def _parse_timestamp(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, int | float):
        seconds = value / 1000 if value > 1e12 else value
        try:
            return datetime.fromtimestamp(seconds, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if text.isdigit():
        return _parse_timestamp(int(text))
    for pattern, kind in _TS_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        candidate = match.group(0)
        try:
            if kind == "iso":
                iso = candidate.replace(",", ".").replace(" Z", "Z").replace(" +", "+")
                # Python's fromisoformat accepts <=6 fractional digits.
                iso = re.sub(r"(\.\d{6})\d+", r"\1", iso)
                parsed = datetime.fromisoformat(iso.replace(" ", "T", 1))
            elif kind == "clf":
                parsed = datetime.strptime(candidate, "%d/%b/%Y:%H:%M:%S %z")
            else:
                year = datetime.now(UTC).year
                parsed = datetime.strptime(f"{year} {candidate}", "%Y %b %d %H:%M:%S")
        except ValueError:
            continue
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def _strip_first(pattern: re.Pattern[str], text: str) -> str:
    return pattern.sub("", text, count=1)


def normalize_level(value: Any) -> LogLevel:
    if value is None:
        return LogLevel.UNKNOWN
    return _LEVEL_ALIASES.get(str(value).strip().upper(), LogLevel.UNKNOWN)


def extract_error_code(text: str) -> str | None:
    for pattern, template in _ERROR_CODE_PATTERNS:
        match = pattern.search(text)
        if match:
            code = match.group(1)
            return template.format(code) if template else code
    return None


def extract_trace_id(text: str) -> str | None:
    match = _TRACE_RE.search(text)
    return match.group(1) if match else None


def service_from_pod(pod: str) -> str:
    return _POD_SUFFIX_RE.sub("", pod) or pod


def extract_service(text: str) -> str | None:
    if match := _SERVICE_KV_RE.search(text):
        return match.group(1)
    if match := _POD_RE.search(text):
        return service_from_pod(match.group(1))
    for match in _SERVICE_BRACKET_RE.finditer(text):
        candidate = match.group(1)
        if candidate.lower() not in _GENERIC_BRACKET_WORDS and not candidate.isdigit():
            return candidate
    if match := _SYSLOG_PROGRAM_RE.search(_strip_first(_TS_PATTERNS[2][0], text)):
        return match.group(1)
    return None


def _infer_level(text: str) -> tuple[LogLevel, bool]:
    if match := _LEVEL_RE.search(text):
        return _LEVEL_ALIASES[match.group(1)], False
    if match := _LEVEL_KV_RE.search(text):
        level = normalize_level(match.group(1))
        if level is not LogLevel.UNKNOWN:
            return level, False
    if match := _K8S_TYPE_RE.search(text):
        return (LogLevel.WARN if match.group(1) == "Warning" else LogLevel.INFO), False
    if _INFER_ERROR_RE.search(text):
        return LogLevel.ERROR, True
    return LogLevel.UNKNOWN, True


_SYSLOG_HEADER_RE = re.compile(r"^\s*\S+\s+[A-Za-z][\w.-]{1,62}(?:\[\d+\])?:\s+")


def _clean_message(text: str) -> str:
    message = text
    syslog = _TS_PATTERNS[2][0].search(text) and not _TS_PATTERNS[0][0].search(text)
    for pattern, _ in _TS_PATTERNS:
        message = _strip_first(pattern, message)
    if syslog:  # drop "host program[pid]:" so identical events from different PIDs group together
        message = _SYSLOG_HEADER_RE.sub("", message, count=1)
    message = _strip_first(_LEVEL_RE, message)
    return message.strip(" \t-:|") or text.strip()


def parse_text_line(line: str, line_number: int, source_file: str | None = None) -> LogEntry:
    level, inferred = _infer_level(line)
    attributes: dict[str, Any] = {"level_inferred": True} if inferred else {}
    return LogEntry(
        line_number=line_number,
        timestamp=_parse_timestamp(line),
        level=level,
        service=extract_service(line),
        message=_clean_message(line),
        error_code=extract_error_code(line),
        trace_id=extract_trace_id(line),
        raw=line,
        source_file=source_file,
        attributes=attributes,
    )


def _pick(record: Mapping[str, Any], field: str) -> tuple[str | None, Any]:
    lowered = {k.lower(): k for k in record}
    for alias in _FIELD_ALIASES[field]:
        if alias in lowered:
            key = lowered[alias]
            value = record[key]
            if value not in (None, ""):
                return key, value
    return None, None


def _flatten(record: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in record.items():
        name = f"{prefix}{key}"
        if isinstance(value, Mapping):
            flat.update(_flatten(value, f"{name}_"))
            flat.setdefault(name, value)
        else:
            flat[name] = value
    return flat


_HTTP_STATUS_KEYS = ("status_code", "http_status", "status", "statuscode", "response_status")


def _http_status(flat: Mapping[str, Any]) -> dict[str, str]:
    """Keep 4xx/5xx HTTP status even when a separate error_code field is present."""
    lowered = {k.lower(): v for k, v in flat.items()}
    for key in _HTTP_STATUS_KEYS:
        value = str(lowered.get(key, "")).strip()
        if re.fullmatch(r"[45]\d{2}", value):
            return {"http_status": f"HTTP_{value}"}
    return {}


def parse_record(
    record: Mapping[str, Any], line_number: int, source_file: str | None = None
) -> LogEntry:
    flat = _flatten(record)
    raw = json.dumps(record, default=str, ensure_ascii=False)
    used: set[str] = set()

    def take(field: str) -> Any:
        key, value = _pick(flat, field)
        if key:
            used.add(key)
        return value

    message_value = take("message")
    message = str(message_value) if message_value is not None else raw
    level_value = take("level")
    level = normalize_level(level_value)
    attributes: dict[str, Any] = {}
    if level is LogLevel.UNKNOWN:
        level, inferred = _infer_level(message)
        if inferred:
            attributes["level_inferred"] = True

    service_key, service_value = _pick(flat, "service")
    service: str | None = None
    if service_key:
        used.add(service_key)
        service = str(service_value)
        if service_key.lower() in ("pod", "object"):
            service = service_from_pod(service.removeprefix("pod/"))
    service = service or extract_service(message)

    attributes.update(_http_status(flat))
    code_key, code_value = _pick(flat, "error_code")
    error_code: str | None = None
    if code_key:
        used.add(code_key)
        code_text = str(code_value).strip()
        if re.fullmatch(r"\d{3}", code_text):
            error_code = f"HTTP_{code_text}" if code_text[0] in "45" else None
        elif code_key.lower() not in ("status",):
            error_code = code_text
    error_code = error_code or extract_error_code(message)

    trace_value = take("trace_id")
    trace_id = str(trace_value) if trace_value is not None else extract_trace_id(message)

    for key, value in flat.items():
        if key not in used and not isinstance(value, Mapping) and len(attributes) < 30:
            attributes[key] = value

    return LogEntry(
        line_number=line_number,
        timestamp=_parse_timestamp(take("timestamp")),
        level=level,
        service=service[:120] if service else None,
        message=message,
        error_code=error_code[:80] if error_code else None,
        trace_id=trace_id[:80] if trace_id else None,
        raw=raw,
        source_file=source_file,
        attributes=attributes,
    )


def _iter_json_records(content: str) -> Iterable[tuple[int, Any]] | None:
    stripped = content.lstrip()
    if stripped.startswith("["):
        try:
            data = safe_json.loads(content)
        except json.JSONDecodeError:
            return None
        return ((i + 1, item) for i, item in enumerate(data))
    if stripped.startswith("{"):
        try:  # single JSON document, possibly wrapping a list
            data = safe_json.loads(content)
            for key in ("logs", "records", "entries", "events", "items", "data"):
                if isinstance(data, dict) and isinstance(data.get(key), list):
                    return ((i + 1, item) for i, item in enumerate(data[key]))
            return iter([(1, data)])
        except json.JSONDecodeError:
            pass
        records: list[tuple[int, Any]] = []
        for number, line in enumerate(content.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                records.append((number, safe_json.loads(line)))
            except json.JSONDecodeError:
                records.append((number, line))
        return records
    return None


class LogParser:
    """Parse a whole file into LogEntry objects with stats. Stateless and thread-safe."""

    def __init__(self, max_entries: int = 50_000) -> None:
        self.max_entries = max_entries

    def parse(
        self, content: str, file_format: str, source_file: str | None = None
    ) -> tuple[list[LogEntry], ParseStats]:
        content = content.replace("\r\n", "\n").lstrip("﻿")
        stats = ParseStats(total_lines=content.count("\n") + (0 if content.endswith("\n") else 1))
        if file_format == "csv":
            entries = self._parse_csv(content, source_file, stats)
        else:
            records = _iter_json_records(content) if file_format in ("json", "log", "txt") else None
            if records is not None:
                stats.detected_format = "json"
                entries = self._parse_json(records, source_file, stats)
            else:
                stats.detected_format = "text"
                entries = self._parse_text(content, source_file, stats)
        if len(entries) > self.max_entries:
            entries = entries[: self.max_entries]
            stats.truncated = True
        stats.parsed_entries = len(entries)
        return entries, stats

    def _parse_text(
        self, content: str, source_file: str | None, stats: ParseStats
    ) -> list[LogEntry]:
        entries: list[LogEntry] = []
        for number, line in enumerate(content.split("\n"), start=1):
            if not line.strip():
                stats.skipped_lines += 1
                continue
            if (
                entries
                and _CONTINUATION_RE.match(line)
                and not _TS_PATTERNS[0][0].match(line.strip())
            ):
                previous = entries[-1]
                previous.raw += "\n" + line
                previous.message += "\n" + line.strip()
                previous.error_code = previous.error_code or extract_error_code(line)
                stats.multiline_merged += 1
                continue
            entries.append(parse_text_line(line, number, source_file))
            if len(entries) > self.max_entries:
                break
        return entries

    def _parse_json(
        self, records: Iterable[tuple[int, Any]], source_file: str | None, stats: ParseStats
    ) -> list[LogEntry]:
        entries: list[LogEntry] = []
        for number, record in records:
            if isinstance(record, Mapping):
                entries.append(parse_record(record, number, source_file))
            elif isinstance(record, str) and record.strip():
                entries.append(parse_text_line(record, number, source_file))
            else:
                stats.skipped_lines += 1
            if len(entries) > self.max_entries:
                break
        return entries

    def _parse_csv(
        self, content: str, source_file: str | None, stats: ParseStats
    ) -> list[LogEntry]:
        stats.detected_format = "csv"
        dialect: type[csv.Dialect]
        try:
            dialect = csv.Sniffer().sniff(content[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(io.StringIO(content), dialect=dialect)
        entries: list[LogEntry] = []
        for index, row in enumerate(reader, start=2):  # header is line 1
            clean = {
                str(k).strip(): (v.strip() if isinstance(v, str) else v)
                for k, v in row.items()
                if k
            }
            if not any(clean.values()):
                stats.skipped_lines += 1
                continue
            entries.append(parse_record(clean, index, source_file))
            if len(entries) > self.max_entries:
                break
        return entries
