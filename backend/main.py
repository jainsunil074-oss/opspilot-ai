"""FastAPI application factory."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from backend import __version__
from backend.api.routes import auth, dashboard, health, incidents, integrations, knowledge, logs
from backend.core.config import Settings, get_settings
from backend.core.exceptions import register_exception_handlers
from backend.core.llm import configure_tracing
from backend.core.logging import configure_logging, get_logger, request_id_ctx
from backend.core.rate_limit import RateLimitMiddleware, build_backend
from backend.services.analysis_runner import IncidentAnalysisRunner
from backend.services.bootstrap import ensure_bootstrap_admin
from database.session import get_session_factory

logger = get_logger("opspilot.api")


def create_app(
    settings: Settings | None = None, runner: IncidentAnalysisRunner | None = None
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    configure_tracing(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        factory = get_session_factory()
        ensure_bootstrap_admin(factory, settings)
        runner: IncidentAnalysisRunner = app.state.analysis_runner
        _ = runner.graph  # build the workflow + create checkpoint tables before serving traffic
        recovered = runner.recover()
        if recovered:
            logger.warning("recovered_interrupted_incidents", extra={"count": recovered})
        logger.info(
            "startup_complete", extra={"env": settings.app_env, "llm_enabled": settings.llm_enabled}
        )
        yield

    app = FastAPI(
        title="OpsPilot AI API",
        version=__version__,
        description="Multi-agent DevOps incident analysis platform",
        lifespan=lifespan,
        docs_url="/docs" if settings.enable_docs else None,
        redoc_url="/redoc" if settings.enable_docs else None,
        openapi_url="/openapi.json" if settings.enable_docs else None,
    )
    app.state.settings = settings
    app.state.analysis_runner = runner or IncidentAnalysisRunner(get_session_factory(), settings)

    register_exception_handlers(app)

    app.add_middleware(
        RateLimitMiddleware,
        backend=build_backend(settings.redis_url),
        default_limit=settings.rate_limit_per_minute,
        login_limit=settings.login_rate_limit_per_minute,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get("X-Request-ID", "")
        rid = (
            incoming
            if 8 <= len(incoming) <= 64 and incoming.replace("-", "").isalnum()
            else uuid.uuid4().hex
        )
        token = request_id_ctx.set(rid)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            request_id_ctx.reset(token)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/"):
            # Incident data and tokens must never be cached by browsers or shared proxies.
            response.headers["Cache-Control"] = "no-store"
        if settings.app_env == "production":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if request.url.path != "/api/health":
            logger.info(
                "http_request",
                extra={
                    "request_id": rid,
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": round((time.perf_counter() - start) * 1000, 1),
                },
            )
        return response

    for router in (
        health.router,
        auth.router,
        logs.router,
        incidents.router,
        dashboard.router,
        knowledge.router,
        integrations.router,
    ):
        app.include_router(router)
    return app


app = create_app()
