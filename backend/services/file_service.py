"""Upload validation, sanitisation, secret redaction and persistent storage of log files."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from sqlalchemy.orm import Session

from backend.core import safe_json
from backend.core.config import Settings
from backend.core.exceptions import PayloadTooLargeError, ValidationFailedError
from backend.core.redaction import redact_text
from database.models import UploadedFile, User

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class IncomingFile:
    filename: str
    content: bytes
    content_type: str | None = None


def sanitize_filename(name: str) -> str:
    base = PurePosixPath(name.replace("\\", "/")).name
    cleaned = _SAFE_NAME_RE.sub("_", base).strip("._") or "upload"
    return cleaned[:200]


def detect_format(filename: str, allowed: tuple[str, ...]) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in allowed:
        raise ValidationFailedError(
            f"Unsupported file type '.{ext}'. Allowed: {', '.join('.' + a for a in allowed)}"
        )
    return ext


def decode_text(content: bytes) -> str:
    if b"\x00" in content[:8192]:
        raise ValidationFailedError("File appears to be binary, expected a text log file")
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("latin-1")


def validate_structure(text: str, file_format: str) -> None:
    stripped = text.strip()
    if not stripped:
        raise ValidationFailedError("File is empty")
    if file_format == "json":
        if stripped[0] not in "[{":
            raise ValidationFailedError(
                "JSON file must contain a JSON array, object, or NDJSON lines"
            )
        try:
            safe_json.loads(stripped)
        except json.JSONDecodeError:
            first = next(line for line in stripped.splitlines() if line.strip())
            try:
                safe_json.loads(first)
            except json.JSONDecodeError as exc:
                raise ValidationFailedError(f"Invalid JSON / NDJSON: {exc.msg}") from exc
    elif file_format == "csv":
        header = next(csv.reader(io.StringIO(stripped)), [])
        if len(header) < 2:
            raise ValidationFailedError("CSV file must have a header row with at least two columns")


class FileService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def store(self, db: Session, user: User, incoming: IncomingFile) -> UploadedFile:
        size = len(incoming.content)
        if size == 0:
            raise ValidationFailedError(f"'{incoming.filename}' is empty")
        if size > self.settings.max_upload_bytes:
            raise PayloadTooLargeError(
                f"'{incoming.filename}' exceeds the {self.settings.max_upload_mb} MB limit"
            )
        filename = sanitize_filename(incoming.filename)
        file_format = detect_format(filename, self.settings.allowed_extensions)
        text = decode_text(incoming.content)
        validate_structure(text, file_format)

        # Secrets are redacted before anything is persisted or sent to an LLM.
        redacted = redact_text(text)
        stored = redacted.text.encode("utf-8")
        record = UploadedFile(
            tenant_id=user.tenant_id,
            uploaded_by=user.id,
            filename=filename,
            content_type=(incoming.content_type or "text/plain")[:100],
            file_format=file_format,
            size_bytes=size,
            sha256=hashlib.sha256(stored).hexdigest(),
            line_count=redacted.text.count("\n") + 1,
            redaction_count=redacted.count,
            content=stored,
        )
        db.add(record)
        db.flush()
        return record
