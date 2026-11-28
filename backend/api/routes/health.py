from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text

from backend import __version__
from backend.api.deps import settings_dep
from backend.core.config import Settings
from backend.schemas.api import HealthOut
from backend.schemas.common import ok
from database.session import get_engine

router = APIRouter(tags=["health"])


@router.get("/api/health", summary="Liveness/readiness check (no auth)")
def health(settings: Settings = Depends(settings_dep)) -> JSONResponse:
    checks: dict[str, str] = {}
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error: {type(exc).__name__}"
    if settings.redis_url:
        try:
            import redis

            redis.Redis.from_url(settings.redis_url, socket_timeout=1).ping()
            checks["redis"] = "ok"
        except Exception as exc:
            checks["redis"] = (
                f"degraded: {type(exc).__name__}"  # non-fatal: rate limiter falls back
            )
    healthy = checks["database"] == "ok"
    body = HealthOut(
        status="ok" if healthy else "unhealthy",
        version=__version__,
        environment=settings.app_env,
        checks=checks,
        llm_enabled=settings.llm_enabled,
        demo_mode=settings.demo_mode,
    )
    return JSONResponse(
        status_code=200 if healthy else 503, content=ok(body).model_dump(mode="json")
    )
