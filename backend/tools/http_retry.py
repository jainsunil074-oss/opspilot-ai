"""HTTP calls with bounded retries: 429 (honouring Retry-After), 5xx and transport errors."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_BACKOFF_SECONDS = 30.0


def _retry_after(response: httpx.Response, fallback: float) -> float:
    try:
        return min(float(response.headers.get("Retry-After", fallback)), MAX_BACKOFF_SECONDS)
    except ValueError:
        return fallback


def request_with_retry(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    max_attempts: int = 3,
    backoff: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    **kwargs: Any,
) -> tuple[httpx.Response, int]:
    """Return (response, attempts). Raises the last transport error if every attempt failed."""
    attempt = 0
    while True:
        attempt += 1
        delay = backoff * 2 ** (attempt - 1)
        try:
            response = client.request(method, url, **kwargs)
        except (httpx.TimeoutException, httpx.TransportError):
            if attempt >= max_attempts:
                raise
            sleep(delay)
            continue
        if response.status_code in RETRY_STATUS and attempt < max_attempts:
            sleep(_retry_after(response, delay))
            continue
        return response, attempt
