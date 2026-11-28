"""Slack Web API client (bot token) and a labelled demo client."""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx

from backend.tools.http_retry import request_with_retry

_HINTS = {
    "not_in_channel": "invite the bot to the channel: /invite @<bot-name>",
    "channel_not_found": "check SLACK_CHANNEL_ID (use the channel ID, e.g. C0123456789, not its name)",
    "invalid_auth": "the bot token is invalid or revoked",
    "not_authed": "no bot token was sent",
    "missing_scope": "add the chat:write scope to the Slack app and reinstall it",
    "account_inactive": "the token belongs to a deleted user/app",
}
_RETRYABLE = {
    "ratelimited",
    "internal_error",
    "fatal_error",
    "service_unavailable",
    "request_timeout",
}


class SlackError(Exception):
    def __init__(self, code: str, *, retryable: bool = False) -> None:
        hint = _HINTS.get(code)
        super().__init__(f"Slack API error '{code}'" + (f": {hint}" if hint else ""))
        self.code = code
        self.retryable = retryable


class SlackClient(Protocol):
    is_demo: bool

    def post_message(
        self, channel: str, text: str, blocks: list[dict[str, Any]]
    ) -> tuple[dict[str, Any], int]: ...

    def check(self) -> dict[str, Any]: ...


class SlackHttpClient:
    is_demo = False

    def __init__(
        self,
        bot_token: str,
        *,
        timeout: float = 15.0,
        max_attempts: int = 3,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        base_url: str = "https://slack.com/api",
    ) -> None:
        self.max_attempts = max_attempts
        self.sleep = sleep
        self._client = httpx.Client(
            base_url=base_url,
            timeout=timeout,
            transport=transport,
            headers={
                "Authorization": f"Bearer {bot_token}",
                "Content-Type": "application/json; charset=utf-8",
            },
        )

    def _call(self, method: str, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
        try:
            response, attempts = request_with_retry(
                self._client,
                "POST",
                f"/{method}",
                json=payload,
                max_attempts=self.max_attempts,
                sleep=self.sleep,
            )
        except httpx.HTTPError as exc:
            raise SlackError("unreachable", retryable=True) from exc
        if response.status_code == 429:
            raise SlackError("ratelimited", retryable=True)
        try:
            body = response.json()
        except ValueError as exc:
            raise SlackError(
                f"http_{response.status_code}", retryable=response.status_code >= 500
            ) from exc
        if not body.get("ok"):
            code = str(body.get("error", "unknown_error"))
            raise SlackError(code, retryable=code in _RETRYABLE)
        return body, attempts

    def post_message(
        self, channel: str, text: str, blocks: list[dict[str, Any]]
    ) -> tuple[dict[str, Any], int]:
        body, attempts = self._call(
            "chat.postMessage",
            {"channel": channel, "text": text, "blocks": blocks, "unfurl_links": False},
        )
        return {"ts": body.get("ts"), "channel": body.get("channel", channel)}, attempts

    def check(self) -> dict[str, Any]:
        body, _ = self._call("auth.test", {})
        return {"team": body.get("team"), "bot_user": body.get("user"), "url": body.get("url")}


class DemoSlackClient:
    """DEMO MODE ONLY: simulates posting; nothing leaves the platform."""

    is_demo = True
    _counter = itertools.count(1)

    def post_message(
        self, channel: str, text: str, blocks: list[dict[str, Any]]
    ) -> tuple[dict[str, Any], int]:
        return {"ts": f"demo.{next(self._counter):06d}", "channel": channel}, 1

    def check(self) -> dict[str, Any]:
        return {"team": "demo", "bot_user": "opspilot-demo", "demo": True}
