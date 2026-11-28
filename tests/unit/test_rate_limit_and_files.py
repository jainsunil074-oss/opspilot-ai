import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.core import rate_limit
from backend.core.exceptions import ValidationFailedError
from backend.core.rate_limit import FailOpenBackend, InMemoryBackend, RateLimitMiddleware
from backend.services.file_service import (
    decode_text,
    detect_format,
    sanitize_filename,
    validate_structure,
)


def test_in_memory_backend_counts_per_window(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(rate_limit.time, "time", lambda: now[0])
    backend = InMemoryBackend()
    assert [backend.hit("k", 60) for _ in range(3)] == [1, 2, 3]
    assert backend.hit("other", 60) == 1
    now[0] += 60
    assert backend.hit("k", 60) == 1


def test_fail_open_backend_falls_back() -> None:
    class Broken:
        def hit(self, key: str, window_seconds: int) -> int:
            raise ConnectionError("redis down")

    assert FailOpenBackend(Broken()).hit("k", 60) == 1


def test_middleware_returns_429_and_exempts_health() -> None:
    app = FastAPI()
    app.add_middleware(
        RateLimitMiddleware, backend=InMemoryBackend(), default_limit=2, login_limit=1
    )

    @app.get("/api/thing")
    def thing() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    client = TestClient(app)
    assert [client.get("/api/thing").status_code for _ in range(3)] == [200, 200, 429]
    blocked = client.get("/api/thing")
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert blocked.headers["Retry-After"] == "60"
    assert all(client.get("/api/health").status_code == 200 for _ in range(5))


def test_sanitize_filename_blocks_traversal() -> None:
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("C:\\logs\\app server.log") == "app_server.log"
    assert sanitize_filename("<script>.log") == "script_.log"
    assert sanitize_filename("...") == "upload"


def test_detect_format() -> None:
    assert detect_format("a.LOG", ("txt", "log", "json", "csv")) == "log"
    with pytest.raises(ValidationFailedError):
        detect_format("a.exe", ("txt", "log"))
    with pytest.raises(ValidationFailedError):
        detect_format("noext", ("txt",))


def test_binary_rejected_and_latin1_fallback() -> None:
    with pytest.raises(ValidationFailedError):
        decode_text(b"\x00\x01\x02ELF")
    assert decode_text("café".encode("latin-1")) == "café"


@pytest.mark.parametrize(
    ("text", "fmt", "ok"),
    [
        ('[{"a":1}]', "json", True),
        ('{"a":1}\n{"a":2}\n', "json", True),
        ("not json", "json", False),
        ("{broken", "json", False),
        ("a,b\n1,2", "csv", True),
        ("single-column\nx", "csv", False),
        ("   ", "txt", False),
        ("plain text", "txt", True),
    ],
)
def test_validate_structure(text: str, fmt: str, ok: bool) -> None:
    if ok:
        validate_structure(text, fmt)
    else:
        with pytest.raises(ValidationFailedError):
            validate_structure(text, fmt)
