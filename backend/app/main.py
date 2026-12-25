"""SmartReport AI — FastAPI application entrypoint."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import auth, checklists, converter, dashboard, files, vault as vault_api
from app.core.config import DEFAULT_DEV_SECRET, PROJECT_ROOT, settings
from app.storage.vault import VaultError

logger = logging.getLogger("smartreport")


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.DEBUG if settings.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # Keep noisy third-party loggers quieter.
    for noisy in ("httpx", "httpcore", "urllib3", "PIL", "multipart"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _configure_logging()
    if settings.is_production and settings.secret_key == DEFAULT_DEV_SECRET:
        raise RuntimeError(
            "SECRET_KEY must be set to a strong, private value when ENVIRONMENT=production."
        )
    settings.ensure_directories()
    try:
        from app.services.conversion_service import (
            cleanup_temp_directory,
            recover_interrupted_conversions,
        )

        cleanup_temp_directory()
        interrupted = recover_interrupted_conversions()
        if interrupted:
            logger.warning("Marked %s interrupted conversion(s) as failed on startup", interrupted)
    except Exception:
        logger.warning("Startup maintenance could not run (is the database migrated?)", exc_info=True)
    yield


def create_app() -> FastAPI:
    is_prod = settings.is_production
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept"],
        max_age=600,
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if not request.url.path.startswith(settings.api_prefix):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                "script-src 'self'; font-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
                "base-uri 'self'; form-action 'self'",
            )
        if is_prod:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.url.path.startswith(settings.api_prefix):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    # ------------------------------------------------------------------ error handlers

    @app.exception_handler(VaultError)
    async def vault_error_handler(_request: Request, exc: VaultError):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, exc: RequestValidationError):
        messages: list[str] = []
        for error in exc.errors():
            loc = [str(part) for part in error.get("loc", []) if part not in ("body", "query", "path")]
            field = ".".join(loc)
            msg = str(error.get("msg", "Invalid value"))
            if msg.startswith("Value error, "):
                msg = msg[len("Value error, ") :]
            messages.append(f"{field}: {msg}" if field else msg)
        detail = "; ".join(messages)[:600] or "The submitted data is invalid."
        return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, content={"detail": detail})

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_request: Request, exc: StarletteHTTPException):
        detail = exc.detail if isinstance(exc.detail, str) else "Request failed."
        headers = getattr(exc, "headers", None)
        return JSONResponse(status_code=exc.status_code, content={"detail": detail}, headers=headers)

    @app.exception_handler(Exception)
    async def unhandled_error_handler(_request: Request, exc: Exception):
        logger.exception("Unhandled server error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "An unexpected server error occurred. Please try again later."},
        )

    # ------------------------------------------------------------------ API routes

    api = settings.api_prefix
    app.include_router(auth.router, prefix=api)
    app.include_router(dashboard.router, prefix=api)
    app.include_router(converter.router, prefix=api)
    app.include_router(checklists.router, prefix=api)
    app.include_router(vault_api.router, prefix=api)
    app.include_router(files.router, prefix=api)

    @app.get(f"{api}/health", tags=["health"])
    def health() -> dict:
        from sqlalchemy import text

        from app.database.session import engine

        db_ok = True
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception:
            db_ok = False
        return {"status": "ok" if db_ok else "degraded", "database": db_ok, "app": settings.app_name}

    # ------------------------------------------------------------------ optional built SPA

    dist = Path(PROJECT_ROOT) / "frontend" / "dist"
    index_file = dist / "index.html"
    if index_file.is_file():
        assets_dir = dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa_fallback(full_path: str):
            if full_path.startswith("api/") or full_path == "api":
                return JSONResponse(status_code=404, content={"detail": "Not found."})
            candidate = (dist / full_path).resolve()
            dist_resolved = dist.resolve()
            if full_path and candidate.is_file() and dist_resolved in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(index_file, headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
