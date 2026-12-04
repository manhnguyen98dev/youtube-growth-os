from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.keyword_routes import router as keyword_router
from app.api.launch_routes import router as launch_router
from app.api.production_routes import router as production_router
from app.api.settings_routes import router as settings_router
from app.api.audience_routes import router as audience_router
from app.api.ops_routes import router as ops_router
from app.api.music_routes import router as music_router
from app.api.account_routes import router as account_router
from app.api.research_routes import router as research_router
from app.api.routes import router
from app.config import get_settings
from app.db import get_engine, get_session
from app.errors import AppError
from app.logging_setup import configure_logging
from app.services.system import recover_after_restart

log = logging.getLogger("growth_os")
VERSION = "0.13.0"


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings)
    get_engine()
    s = next(get_session())
    try:
        n = recover_after_restart(s)
        if n:
            log.warning("Marked %d running job(s) as interrupted after restart", n)
        from app.services.maintenance import recover_long_runs
        r = recover_long_runs(s)
        if any(r.values()):
            log.warning("Restart recovery: %s", r)
    except Exception:  # DB not migrated yet
        log.exception("Startup recovery skipped — run `alembic upgrade head`")
    finally:
        s.close()
    from app.services import scheduler
    s = next(get_session())
    try:
        scheduler.start(s)
    except Exception:
        log.exception("Scheduler failed to start")
    finally:
        s.close()
    log.info("YouTube Growth OS API %s started on %s:%s (env=%s)", VERSION, settings.api_host, settings.api_port, settings.app_env)
    yield
    scheduler.shutdown()
    get_engine().dispose()
    log.info("Shutdown complete")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="YouTube Growth OS AI — local API", version=VERSION, lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=False,
                       allow_methods=["*"], allow_headers=["*"])

    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        return JSONResponse(status_code=exc.status_code,
                            content={"error": {"code": exc.code, "message": exc.message, "details": exc.details}})

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException):
        detail = exc.detail if isinstance(exc.detail, dict) else {"code": "http_error", "message": str(exc.detail)}
        return JSONResponse(status_code=exc.status_code, content={"error": detail})

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={"error": {
            "code": "validation_error", "message": "Invalid request", "details": {"errors": exc.errors()}}},
            )

    @app.get("/health")
    def health():
        from sqlalchemy import text
        with get_engine().connect() as c:
            c.execute(text("SELECT 1"))
        return {"status": "ok", "version": VERSION}

    app.include_router(router)
    app.include_router(research_router)
    app.include_router(keyword_router)
    app.include_router(launch_router)
    app.include_router(production_router)
    app.include_router(settings_router)
    app.include_router(audience_router)
    app.include_router(ops_router)
    app.include_router(music_router)
    app.include_router(account_router)
    return app


app = create_app()
