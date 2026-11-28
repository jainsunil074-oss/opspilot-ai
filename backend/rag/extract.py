"""Text extraction + cleaning for knowledge-base documents."""

from __future__ import annotations

import contextlib
import io
import json
import re
import unicodedata

from backend.core import safe_json
from backend.core.exceptions import ValidationFailedError

SUPPORTED_DOC_TYPES = ("txt", "md", "markdown", "log", "json", "csv", "pdf")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def extract_text(filename: str, content: bytes) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in SUPPORTED_DOC_TYPES:
        raise ValidationFailedError(
            f"Unsupported document type '.{ext}'. Allowed: {', '.join(SUPPORTED_DOC_TYPES)}"
        )
    if ext == "pdf":
        text = _pdf_text(content)
    else:
        if b"\x00" in content[:8192]:
            raise ValidationFailedError("Document appears to be binary")
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("latin-1")
        if ext == "json":
            with contextlib.suppress(
                json.JSONDecodeError
            ):  # pretty-print so chunks follow structure
                text = json.dumps(safe_json.loads(text), indent=1, ensure_ascii=False)
    cleaned = clean_text(text)
    if len(cleaned) < 20:
        raise ValidationFailedError("Document contains no extractable text")
    return cleaned


def _pdf_text(content: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            raise ValidationFailedError("Encrypted PDFs are not supported")
        return "\n\n".join(page.extract_text() or "" for page in reader.pages[:200])
    except PdfReadError as exc:
        raise ValidationFailedError(f"Could not read PDF: {exc}") from exc


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
