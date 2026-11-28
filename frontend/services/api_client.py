"""Thin REST/SSE client for the OpsPilot backend. The frontend never touches the database or agents."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from typing import Any

import httpx

DEFAULT_BACKEND_URL = os.environ.get("BACKEND_URL", "http://localhost:8000").rstrip("/")
# Generous default: a sleeping free-tier backend on Render needs ~1 minute to wake up.
DEFAULT_TIMEOUT = float(os.environ.get("BACKEND_TIMEOUT_SECONDS", "30"))


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details

    def __str__(self) -> str:
        if self.code == "validation_error" and isinstance(self.details, list):
            fields = ", ".join(".".join(str(p) for p in d.get("loc", [])[1:]) for d in self.details)
            return f"{self.message}: {fields}" if fields else self.message
        return self.message


class ApiClient:
    def __init__(
        self,
        base_url: str = DEFAULT_BACKEND_URL,
        token: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.base_url = base_url
        self.token = token
        self.timeout = timeout

    # ------------------------------------------------------------------ core
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = httpx.request(
                method,
                f"{self.base_url}{path}",
                headers=self._headers(),
                timeout=kwargs.pop("timeout", self.timeout),
                **kwargs,
            )
        except httpx.HTTPError as exc:
            raise ApiError(
                0, "backend_unreachable", f"Backend unreachable at {self.base_url}: {exc}"
            ) from exc
        try:
            body = response.json()
        except ValueError:
            raise ApiError(response.status_code, "invalid_response", response.text[:300]) from None
        if not response.is_success or not body.get("success", False):
            err = body.get("error") or {}
            raise ApiError(
                response.status_code,
                err.get("code", "error"),
                err.get("message", "Request failed"),
                err.get("details"),
            )
        return body.get("data")

    # ------------------------------------------------------------------ endpoints
    def health(self) -> dict[str, Any]:
        try:
            response = httpx.get(f"{self.base_url}/api/health", timeout=5)
            return response.json().get("data") or {}
        except (httpx.HTTPError, ValueError):
            return {"status": "unreachable"}

    def login(self, email: str, password: str) -> dict[str, Any]:
        return self._request("POST", "/api/auth/login", json={"email": email, "password": password})

    def me(self) -> dict[str, Any]:
        return self._request("GET", "/api/auth/me")

    def upload_logs(self, files: list[tuple[str, bytes, str]]) -> list[dict[str, Any]]:
        multipart = [("files", (name, content, ctype)) for name, content, ctype in files]
        return self._request("POST", "/api/logs/upload", files=multipart)

    def analyze(self, file_ids: list[str], title: str | None = None) -> dict[str, Any]:
        return self._request(
            "POST", "/api/incidents/analyze", json={"file_ids": file_ids, "title": title or None}
        )

    def incidents(self, **params: Any) -> dict[str, Any]:
        clean = {k: v for k, v in params.items() if v not in (None, "", [])}
        return self._request("GET", "/api/incidents", params=clean)

    def incident(self, incident_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/incidents/{incident_id}")

    def agents(self, incident_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/api/incidents/{incident_id}/agents")

    def logs(
        self, incident_id: str, levels: list[str] | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        return self._request(
            "GET",
            f"/api/incidents/{incident_id}/logs",
            params={"level": levels or [], "limit": limit},
        )

    def resolve(self, incident_id: str) -> dict[str, Any]:
        return self._request("POST", f"/api/incidents/{incident_id}/resolve")

    def services(self) -> list[str]:
        return self._request("GET", "/api/incidents/services")

    def dashboard(self, days: int = 30) -> dict[str, Any]:
        return self._request("GET", "/api/dashboard/stats", params={"days": days})

    # ------------------------------------------------------------------ approvals
    def approve(self, incident_id: str, comment: str | None = None) -> dict[str, Any]:
        return self._request(
            "POST", f"/api/incidents/{incident_id}/approve", json={"comment": comment}
        )

    def reject(self, incident_id: str, comment: str | None = None) -> dict[str, Any]:
        return self._request(
            "POST", f"/api/incidents/{incident_id}/reject", json={"comment": comment}
        )

    # ------------------------------------------------------------------ knowledge base
    def kb_upload(
        self, name: str, content: bytes, doc_type: str, title: str | None
    ) -> dict[str, Any]:
        data = {"doc_type": doc_type, **({"title": title} if title else {})}
        return self._request(
            "POST", "/api/knowledge/upload", files={"file": (name, content)}, data=data, timeout=120
        )

    def kb_list(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        try:
            response = httpx.get(
                f"{self.base_url}/api/knowledge", headers=self._headers(), timeout=self.timeout
            )
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ApiError(0, "backend_unreachable", str(exc)) from exc
        if not body.get("success"):
            err = body.get("error") or {}
            raise ApiError(
                response.status_code, err.get("code", "error"), err.get("message", "Request failed")
            )
        return body["data"], body.get("meta", {})

    def kb_search(self, q: str, top_k: int = 5) -> list[dict[str, Any]]:
        return self._request("GET", "/api/knowledge/search", params={"q": q, "top_k": top_k})

    def kb_delete(self, doc_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/api/knowledge/{doc_id}")

    def kb_reindex(self, doc_id: str) -> dict[str, Any]:
        return self._request("POST", f"/api/knowledge/{doc_id}/reindex", timeout=120)

    # ------------------------------------------------------------------ integrations
    def integrations(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/integrations")

    def save_slack(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        return self._request("POST", "/api/integrations/slack", json=payload)

    def save_jira(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        return self._request("POST", "/api/integrations/jira", json=payload)

    def test_integration(self, provider: str) -> dict[str, Any]:
        return self._request("POST", f"/api/integrations/{provider}/test", timeout=60)

    def stream(
        self, incident_id: str, max_seconds: float = 300
    ) -> Iterator[tuple[str, dict[str, Any]]]:
        """Yield (event, data) tuples from the incident SSE stream until it completes."""
        timeout = httpx.Timeout(connect=5, read=max_seconds, write=10, pool=5)
        url = f"{self.base_url}/api/incidents/{incident_id}/stream"
        with httpx.stream("GET", url, headers=self._headers(), timeout=timeout) as response:
            if response.status_code != 200:
                raise ApiError(
                    response.status_code, "stream_error", "Could not open progress stream"
                )
            event = "message"
            for line in response.iter_lines():
                if line.startswith("event:"):
                    event = line.split(":", 1)[1].strip()
                elif line.startswith("data:"):
                    yield event, json.loads(line.split(":", 1)[1])
                    if event in ("complete", "timeout", "awaiting_approval"):
                        return
