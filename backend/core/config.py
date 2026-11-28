"""Environment-driven application settings (12-factor). No secrets are hard-coded for production."""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_LOCAL_SECRET = "change-me-local-dev-only-secret-key-32chars"  # noqa: S105 - local-only default


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    app_name: str = "OpsPilot AI"
    app_env: Literal["local", "test", "production"] = "local"
    log_level: str = "INFO"
    port: int = 8000

    secret_key: str = _LOCAL_SECRET
    access_token_expire_minutes: int = 480
    jwt_algorithm: str = "HS256"
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:8501"]
    )
    demo_mode: bool = False
    enable_docs: bool = True  # Swagger UI at /docs; can be disabled in production

    admin_email: str = "admin@opspilot.local"
    admin_password: str = "ChangeMe123!"  # noqa: S105 - bootstrap only, override via env
    # Recovery switch: on startup, (re)set the admin account to ADMIN_EMAIL / ADMIN_PASSWORD.
    # Turn it on for one deploy when locked out, then turn it off again.
    admin_reset_on_start: bool = False
    default_tenant_name: str = "Default"

    database_url: str = "postgresql+psycopg://opspilot:opspilot@localhost:5432/opspilot"
    redis_url: str | None = None

    max_upload_mb: int = 10
    max_log_lines: int = 50_000
    allowed_extensions: tuple[str, ...] = ("txt", "log", "json", "csv")

    rate_limit_per_minute: int = 120
    login_rate_limit_per_minute: int = 10

    critical_services: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["payment", "checkout", "billing", "auth"]
    )
    recurring_threshold: int = 3

    llm_provider: Literal["openai", "none"] = "openai"
    llm_model: str = "gpt-4o-mini"
    llm_timeout_seconds: int = 60
    openai_api_key: str | None = None
    openai_base_url: str | None = None  # e.g. https://openrouter.ai/api/v1 for OpenRouter keys

    langsmith_tracing: bool = False
    langsmith_api_key: str | None = None
    langsmith_project: str = "opspilot-ai"

    # ---- RAG
    embedding_model: str = "text-embedding-3-small"
    rag_top_k: int = 5
    rag_min_similarity: float = 0.25
    max_kb_upload_mb: int = 5

    # ---- Workflow / external actions
    require_approval: bool = True
    frontend_url: str = "http://localhost:8501"
    jira_dedup_hours: int = 24
    slack_dedup_minutes: int = 60
    encryption_key: str | None = None  # Fernet key material for integration secrets

    # ---- Slack (env defaults; per-tenant settings in the DB override these)
    slack_bot_token: str | None = None
    slack_channel_id: str | None = None
    slack_notify_min_severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"] = "HIGH"

    # ---- JIRA Cloud
    jira_base_url: str | None = None
    jira_email: str | None = None
    jira_api_token: str | None = None
    jira_project_key: str | None = None
    jira_issue_type: str = "Task"
    jira_create_for_high: bool = True

    integration_timeout_seconds: float = 15.0
    integration_max_attempts: int = 3

    @field_validator(
        "slack_bot_token",
        "slack_channel_id",
        "jira_base_url",
        "jira_email",
        "jira_api_token",
        "jira_project_key",
        "encryption_key",
        "openai_base_url",
        mode="before",
    )
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        # Blank values and leftover "# placeholder" comments mean "not configured".
        if isinstance(value, str) and (not value.strip() or value.strip().startswith("#")):
            return None
        return value

    @property
    def checkpoint_db_url(self) -> str:
        """psycopg (LangGraph checkpointer) wants a plain libpq URL without the SQLAlchemy driver."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)

    @field_validator("cors_origins", "critical_services", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_db_url(cls, value: object) -> object:
        # Render/Heroku style URLs use postgres:// - SQLAlchemy needs an explicit driver.
        if isinstance(value, str):
            for prefix in ("postgres://", "postgresql://"):
                if value.startswith(prefix):
                    return "postgresql+psycopg://" + value[len(prefix) :]
        return value

    @field_validator("openai_api_key", "redis_url", "langsmith_api_key", mode="before")
    @classmethod
    def _empty_to_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.app_env == "production":
            if self.secret_key == _LOCAL_SECRET or len(self.secret_key) < 32:
                raise ValueError(
                    "SECRET_KEY must be set to a random value of >= 32 chars in production"
                )
            if len(self.admin_password) < 10:
                raise ValueError("ADMIN_PASSWORD must be at least 10 characters in production")
            if self.admin_password == "ChangeMe123!":  # noqa: S105
                raise ValueError("ADMIN_PASSWORD must be overridden in production")
        return self

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def llm_enabled(self) -> bool:
        return self.llm_provider == "openai" and bool(self.openai_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
