from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.api.deps import client_ip, get_db, require_role, settings_dep
from backend.core.config import Settings
from backend.schemas.api import IntegrationOut, IntegrationTestOut, JiraSettingsIn, SlackSettingsIn
from backend.schemas.common import ApiResponse, Role, ok
from backend.services.audit import record_audit
from backend.services.integrations import IntegrationService
from database.models import User

router = APIRouter(prefix="/api/integrations", tags=["integrations"])
admin_only = require_role(Role.ADMIN)


def _view(db: Session, settings: Settings, user: User) -> list[IntegrationOut]:
    return [
        IntegrationOut(**item)
        for item in IntegrationService(db, settings).public_view(user.tenant_id)
    ]


@router.get(
    "",
    response_model=ApiResponse[list[IntegrationOut]],
    summary="Integration status (secrets masked)",
)
def list_integrations(
    user: User = Depends(admin_only),
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
) -> ApiResponse[list[IntegrationOut]]:
    return ok(_view(db, settings, user))


@router.post("/slack", response_model=ApiResponse[list[IntegrationOut]])
def save_slack(
    body: SlackSettingsIn,
    request: Request,
    user: User = Depends(admin_only),
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
) -> ApiResponse[list[IntegrationOut]]:
    IntegrationService(db, settings).save_slack(
        user.tenant_id,
        user.id,
        enabled=body.enabled,
        bot_token=body.bot_token,
        channel_id=body.channel_id,
        notify_min_severity=body.notify_min_severity,
    )
    record_audit(
        db,
        "integration.slack_updated",
        tenant_id=user.tenant_id,
        user_id=user.id,
        resource_type="integration",
        resource_id="slack",
        details={"enabled": body.enabled, "token_changed": bool(body.bot_token)},
        ip_address=client_ip(request),
    )
    return ok(_view(db, settings, user))


@router.post("/jira", response_model=ApiResponse[list[IntegrationOut]])
def save_jira(
    body: JiraSettingsIn,
    request: Request,
    user: User = Depends(admin_only),
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
) -> ApiResponse[list[IntegrationOut]]:
    IntegrationService(db, settings).save_jira(
        user.tenant_id,
        user.id,
        enabled=body.enabled,
        base_url=body.base_url,
        email=body.email,
        api_token=body.api_token,
        project_key=body.project_key,
        issue_type=body.issue_type,
        create_for_high=body.create_for_high,
    )
    record_audit(
        db,
        "integration.jira_updated",
        tenant_id=user.tenant_id,
        user_id=user.id,
        resource_type="integration",
        resource_id="jira",
        details={"enabled": body.enabled, "token_changed": bool(body.api_token)},
        ip_address=client_ip(request),
    )
    return ok(_view(db, settings, user))


@router.post(
    "/{provider}/test",
    response_model=ApiResponse[IntegrationTestOut],
    summary="Verify credentials against the real API (no ticket/message is created)",
)
def test_integration(
    provider: Literal["slack", "jira"],
    request: Request,
    user: User = Depends(admin_only),
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
) -> ApiResponse[IntegrationTestOut]:
    service = IntegrationService(db, settings)
    factory = request.app.state.analysis_runner.integrations
    try:
        if provider == "slack":
            slack_cfg = service.slack(user.tenant_id)
            slack = factory.slack_client(slack_cfg)
            if slack is None:
                return ok(
                    IntegrationTestOut(
                        provider=provider, ok=False, detail="Slack is not configured"
                    )
                )
            detail = slack.check()
            detail["channel_id"] = slack_cfg.channel_id
        else:
            jira_cfg = service.jira(user.tenant_id)
            jira = factory.jira_client(jira_cfg)
            if jira is None:
                return ok(
                    IntegrationTestOut(provider=provider, ok=False, detail="JIRA is not configured")
                )
            detail = jira.check(jira_cfg.project_key or "")
            if jira_cfg.issue_type not in detail.get("issue_types", [jira_cfg.issue_type]):
                return ok(
                    IntegrationTestOut(
                        provider=provider,
                        ok=False,
                        detail={
                            **detail,
                            "error": f"Issue type '{jira_cfg.issue_type}' does not exist in this project",
                        },
                    )
                )
    except Exception as exc:  # report, don't crash: this endpoint exists to diagnose setup problems
        return ok(IntegrationTestOut(provider=provider, ok=False, detail=str(exc)[:500]))
    return ok(IntegrationTestOut(provider=provider, ok=True, detail=detail))
