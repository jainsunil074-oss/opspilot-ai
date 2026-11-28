"""Fixed-window API rate limiting. Redis-backed when REDIS_URL is set, in-memory otherwise."""

from __future__ import annotations

import threading
import time
from typing import Protocol

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from backend.core.exceptions import error_body
from backend.core.logging import get_logger

logger = get_logger(__name__)


class RateLimitBackend(Protocol):
    def hit(self, key: str, window_seconds: int) -> int:
        """Register a hit and return the count within the current window."""
        ...


class InMemoryBackend:
    def __init__(self) -> None:
        self._counts: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, window_seconds: int) -> int:
        window = int(time.time() // window_seconds)
        with self._lock:
            current_window, count = self._counts.get(key, (window, 0))
            count = count + 1 if current_window == window else 1
            self._counts[key] = (window, count)
            if len(self._counts) > 10_000:  # bound memory: drop stale windows
                self._counts = {k: v for k, v in self._counts.items() if v[0] == window}
            return count


class RedisBackend:
    def __init__(self, url: str) -> None:
        import redis

        self._client = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)

    def hit(self, key: str, window_seconds: int) -> int:
        window = int(time.time() // window_seconds)
        redis_key = f"rl:{key}:{window}"
        pipe = self._client.pipeline()
        pipe.incr(redis_key)
        pipe.expire(redis_key, window_seconds + 1)
        count, _ = pipe.execute()
        return int(count)


class FailOpenBackend:
    """Use the primary backend; fall back to in-memory if it errors (e.g. Redis unavailable)."""

    def __init__(self, primary: RateLimitBackend) -> None:
        self._primary = primary
        self._fallback = InMemoryBackend()

    def hit(self, key: str, window_seconds: int) -> int:
        try:
            return self._primary.hit(key, window_seconds)
        except Exception:
            logger.warning("rate_limit_backend_unavailable_fallback_memory")
            return self._fallback.hit(key, window_seconds)


def build_backend(redis_url: str | None) -> RateLimitBackend:
    return FailOpenBackend(RedisBackend(redis_url)) if redis_url else InMemoryBackend()


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app: object,
        *,
        backend: RateLimitBackend,
        default_limit: int,
        login_limit: int,
        window_seconds: int = 60,
    ) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self.backend = backend
        self.default_limit = default_limit
        self.login_limit = login_limit
        self.window_seconds = window_seconds

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if not path.startswith("/api/") or path == "/api/health":
            return await call_next(request)
        client = request.client.host if request.client else "unknown"
        is_login = path == "/api/auth/login"
        limit = self.login_limit if is_login else self.default_limit
        bucket = "login" if is_login else "api"
        count = self.backend.hit(f"{bucket}:{client}", self.window_seconds)
        if count > limit:
            return JSONResponse(
                status_code=429,
                content=error_body("rate_limited", "Too many requests, slow down"),
                headers={"Retry-After": str(self.window_seconds)},
            )
        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(max(0, limit - count))
        return response
