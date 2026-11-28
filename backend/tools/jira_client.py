"""JIRA Cloud REST API v3 client (basic auth: account email + API token) and a labelled demo client."""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx

from backend.tools.http_retry import request_with_retry


class JiraError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        errors: dict[str, Any] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.errors = errors or {}
        self.retryable = retryable


class JiraClient(Protocol):
    is_demo: bool
    base_url: str

    def create_issue(self, fields: dict[str, Any]) -> tuple[dict[str, str], int]: ...

    def check(self, project_key: str) -> dict[str, Any]: ...


def _error_message(response: httpx.Response) -> tuple[str, dict[str, Any]]:
    try:
        body = response.json()
    except ValueError:
        return response.text[:300] or response.reason_phrase, {}
    messages = body.get("errorMessages") or []
    errors = body.get("errors") or {}
    text = "; ".join([*messages, *(f"{k}: {v}" for k, v in errors.items())]) or str(body)[:300]
    return text, errors


class JiraHttpClient:
    is_demo = False

    def __init__(
        self,
        base_url: str,
        email: str,
        api_token: str,
        *,
        timeout: float = 15.0,
        max_attempts: int = 3,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.max_attempts = max_attempts
        self.sleep = sleep
        self._client = httpx.Client(
            base_url=self.base_url,
            auth=(email, api_token),
            timeout=timeout,
            transport=transport,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
        )

    def _call(self, method: str, path: str, **kwargs: Any) -> tuple[httpx.Response, int]:
        try:
            response, attempts = request_with_retry(
                self._client,
                method,
                path,
                max_attempts=self.max_attempts,
                sleep=self.sleep,
                **kwargs,
            )
        except httpx.HTTPError as exc:
            raise JiraError(f"JIRA unreachable: {type(exc).__name__}", retryable=True) from exc
        if response.status_code in (401, 403):
            raise JiraError(
                "JIRA rejected the credentials (check JIRA_EMAIL / JIRA_API_TOKEN and project permissions)",
                status=response.status_code,
            )
        return response, attempts

    def create_issue(self, fields: dict[str, Any]) -> tuple[dict[str, str], int]:
        response, attempts = self._call("POST", "/rest/api/3/issue", json={"fields": fields})
        if response.status_code != 201:
            message, errors = _error_message(response)
            raise JiraError(
                f"JIRA create issue failed ({response.status_code}): {message}",
                status=response.status_code,
                errors=errors,
                retryable=response.status_code >= 500 or response.status_code == 429,
            )
        body = response.json()
        return {
            "key": body["key"],
            "id": str(body.get("id", "")),
            "url": f"{self.base_url}/browse/{body['key']}",
        }, attempts

    def check(self, project_key: str) -> dict[str, Any]:
        me, _ = self._call("GET", "/rest/api/3/myself")
        if me.status_code != 200:
            raise JiraError(f"JIRA auth check failed ({me.status_code})", status=me.status_code)
        project, _ = self._call("GET", f"/rest/api/3/project/{project_key}")
        if project.status_code != 200:
            message, _ = _error_message(project)
            raise JiraError(
                f"Project '{project_key}' not accessible: {message}", status=project.status_code
            )
        body = project.json()
        return {
            "account": me.json().get("displayName"),
            "project": body.get("name"),
            "issue_types": [
                t.get("name") for t in body.get("issueTypes", []) if not t.get("subtask")
            ],
        }


class DemoJiraClient:
    """DEMO MODE ONLY: simulates ticket creation; every ticket is labelled as a demo."""

    is_demo = True
    base_url = "https://demo.invalid"
    _counter = itertools.count(1)

    def create_issue(self, fields: dict[str, Any]) -> tuple[dict[str, str], int]:
        key = f"{fields.get('project', {}).get('key', 'DEMO')}-DEMO{next(self._counter)}"
        return {"key": key, "id": key, "url": f"{self.base_url}/browse/{key}"}, 1

    def check(self, project_key: str) -> dict[str, Any]:
        return {"account": "demo", "project": project_key, "issue_types": ["Task"], "demo": True}
