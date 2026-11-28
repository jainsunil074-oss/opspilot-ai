"""Integration configuration (Slack, JIRA): env defaults + per-tenant overrides with encrypted secrets."""

from __future__ import annotations

import ipaddress
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.config import Settings
from backend.core.crypto import SecretCipher, mask
from backend.core.exceptions import ValidationFailedError
from backend.core.logging import get_logger
from backend.tools.jira_client import DemoJiraClient, JiraClient, JiraHttpClient
from backend.tools.slack_client import DemoSlackClient, SlackClient, SlackHttpClient
from database.models import IntegrationConfig

logger = get_logger(__name__)


@dataclass(frozen=True)
class SlackConfig:
    enabled: bool
    bot_token: str | None
    channel_id: str | None
    notify_min_severity: str
    source: str

    @property
    def configured(self) -> bool:
        return bool(self.bot_token and self.channel_id)


@dataclass(frozen=True)
class JiraConfig:
    enabled: bool
    base_url: str | None
    email: str | None
    api_token: str | None
    project_key: str | None
    issue_type: str
    create_for_high: bool
    source: str

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.email and self.api_token and self.project_key)


def validate_jira_url(url: str) -> str:
    """HTTPS only and no internal/loopback hosts (SSRF guard)."""
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValidationFailedError(
            "JIRA URL must be an https:// URL, e.g. https://your-site.atlassian.net"
        )
    host = parsed.hostname.lower()
    if host in {"localhost"} or host.endswith((".local", ".internal")):
        raise ValidationFailedError("JIRA URL must be a public host")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip and (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved):
        raise ValidationFailedError("JIRA URL must be a public host")
    return f"https://{host}" + (f":{parsed.port}" if parsed.port else "") + parsed.path.rstrip("/")


class IntegrationFactory:
    """Builds API clients. `transports` lets tests plug in httpx.MockTransport (never used in prod)."""

    def __init__(
        self,
        settings: Settings,
        transports: dict[str, httpx.BaseTransport] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        self.transports = transports or {}
        self.sleep = sleep

    def slack_client(self, cfg: SlackConfig) -> SlackClient | None:
        if cfg.enabled and cfg.configured:
            return SlackHttpClient(
                cfg.bot_token or "",
                timeout=self.settings.integration_timeout_seconds,
                max_attempts=self.settings.integration_max_attempts,
                transport=self.transports.get("slack"),
                sleep=self.sleep,
            )
        return DemoSlackClient() if self.settings.demo_mode else None

    def jira_client(self, cfg: JiraConfig) -> JiraClient | None:
        if cfg.enabled and cfg.configured:
            return JiraHttpClient(
                cfg.base_url or "",
                cfg.email or "",
                cfg.api_token or "",
                timeout=self.settings.integration_timeout_seconds,
                max_attempts=self.settings.integration_max_attempts,
                transport=self.transports.get("jira"),
                sleep=self.sleep,
            )
        return DemoJiraClient() if self.settings.demo_mode else None


class IntegrationService:
    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.cipher = SecretCipher(settings.encryption_key or settings.secret_key)

    def _row(self, tenant_id: uuid.UUID, provider: str) -> IntegrationConfig | None:
        return self.db.scalar(
            select(IntegrationConfig).where(
                IntegrationConfig.tenant_id == tenant_id, IntegrationConfig.provider == provider
            )
        )

    # ------------------------------------------------------------------ effective config
    def slack(self, tenant_id: uuid.UUID) -> SlackConfig:
        s = self.settings
        row = self._row(tenant_id, "slack")
        if row is None:
            return SlackConfig(
                enabled=bool(s.slack_bot_token and s.slack_channel_id),
                bot_token=s.slack_bot_token,
                channel_id=s.slack_channel_id,
                notify_min_severity=s.slack_notify_min_severity,
                source="env",
            )
        secrets = self.cipher.decrypt(row.encrypted_secrets)
        return SlackConfig(
            enabled=row.is_enabled,
            bot_token=secrets.get("bot_token") or s.slack_bot_token,
            channel_id=row.config.get("channel_id") or s.slack_channel_id,
            notify_min_severity=row.config.get("notify_min_severity", s.slack_notify_min_severity),
            source="settings",
        )

    def jira(self, tenant_id: uuid.UUID) -> JiraConfig:
        s = self.settings
        row = self._row(tenant_id, "jira")
        if row is None:
            configured = bool(
                s.jira_base_url and s.jira_email and s.jira_api_token and s.jira_project_key
            )
            return JiraConfig(
                enabled=configured,
                base_url=s.jira_base_url and s.jira_base_url.rstrip("/"),
                email=s.jira_email,
                api_token=s.jira_api_token,
                project_key=s.jira_project_key,
                issue_type=s.jira_issue_type,
                create_for_high=s.jira_create_for_high,
                source="env",
            )
        secrets = self.cipher.decrypt(row.encrypted_secrets)
        c = row.config
        return JiraConfig(
            enabled=row.is_enabled,
            base_url=c.get("base_url") or s.jira_base_url,
            email=c.get("email") or s.jira_email,
            api_token=secrets.get("api_token") or s.jira_api_token,
            project_key=c.get("project_key") or s.jira_project_key,
            issue_type=c.get("issue_type") or s.jira_issue_type,
            create_for_high=bool(c.get("create_for_high", s.jira_create_for_high)),
            source="settings",
        )

    # ------------------------------------------------------------------ writes
    def _upsert(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        provider: str,
        *,
        enabled: bool,
        config: dict[str, Any],
        secrets: dict[str, str | None],
    ) -> None:
        row = self._row(tenant_id, provider)
        if row is None:
            row = IntegrationConfig(tenant_id=tenant_id, provider=provider)
            self.db.add(row)
        existing = self.cipher.decrypt(row.encrypted_secrets) if row.encrypted_secrets else {}
        merged = {
            **existing,
            **{k: v for k, v in secrets.items() if v},
        }  # blank = keep existing secret
        row.config = config
        row.encrypted_secrets = self.cipher.encrypt(merged) if merged else None
        row.is_enabled = enabled
        row.updated_by = user_id
        self.db.flush()

    def save_slack(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        enabled: bool,
        bot_token: str | None,
        channel_id: str,
        notify_min_severity: str,
    ) -> None:
        self._upsert(
            tenant_id,
            user_id,
            "slack",
            enabled=enabled,
            config={"channel_id": channel_id.strip(), "notify_min_severity": notify_min_severity},
            secrets={"bot_token": bot_token},
        )

    def save_jira(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        enabled: bool,
        base_url: str,
        email: str,
        api_token: str | None,
        project_key: str,
        issue_type: str,
        create_for_high: bool,
    ) -> None:
        self._upsert(
            tenant_id,
            user_id,
            "jira",
            enabled=enabled,
            config={
                "base_url": validate_jira_url(base_url),
                "email": email.strip(),
                "project_key": project_key.strip(),
                "issue_type": issue_type.strip(),
                "create_for_high": create_for_high,
            },
            secrets={"api_token": api_token},
        )

    # ------------------------------------------------------------------ public (masked) view
    def public_view(self, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
        slack, jira = self.slack(tenant_id), self.jira(tenant_id)
        llm = {
            "provider": "openai",
            "enabled": self.settings.llm_enabled,
            "configured": self.settings.llm_enabled,
            "source": "env",
            "demo": False,
            "config": {
                "model": self.settings.llm_model,
                "embedding_model": self.settings.embedding_model,
                "base_url": self.settings.openai_base_url or "https://api.openai.com/v1",
            },
            "secrets": {"api_key": mask(self.settings.openai_api_key)},
        }
        return [
            llm,
            {
                "provider": "slack",
                "enabled": slack.enabled,
                "configured": slack.configured,
                "source": slack.source,
                "demo": self.settings.demo_mode and not slack.configured,
                "config": {
                    "channel_id": slack.channel_id,
                    "notify_min_severity": slack.notify_min_severity,
                },
                "secrets": {"bot_token": mask(slack.bot_token)},
            },
            {
                "provider": "jira",
                "enabled": jira.enabled,
                "configured": jira.configured,
                "source": jira.source,
                "demo": self.settings.demo_mode and not jira.configured,
                "config": {
                    "base_url": jira.base_url,
                    "email": jira.email,
                    "project_key": jira.project_key,
                    "issue_type": jira.issue_type,
                    "create_for_high": jira.create_for_high,
                },
                "secrets": {"api_token": mask(jira.api_token)},
            },
        ]
