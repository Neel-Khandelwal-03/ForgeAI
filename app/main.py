"""FastAPI application entry point.

    uvicorn app.main:app --host 0.0.0.0 --port $PORT
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.deps import RateLimiter, Services
from app.api.routes import router
from app.core.config import get_settings
from app.core.errors import ForgeError
from app.core.logging import configure_logging, get_logger
from app.storage.db import init_db

log = get_logger("forgeai")


def create_app(services: Services | None = None) -> FastAPI:
    settings = get_settings()  # validates configuration; raises on invalid env
    configure_logging(settings.LOG_LEVEL)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db(settings)
        svc = services or Services()
        app.state.services = svc
        svc.repo.ensure_public_workspace()
        if settings.AUTO_IMPORT_DEMOS and settings.APP_ENV != "test":
            try:
                from pathlib import Path

                from scripts.import_demos import import_all

                imported = import_all(Path(__file__).resolve().parents[1] / "demos", skip_existing=True)
                if imported:
                    log.info("imported demo runs: %s", imported)
            except Exception:
                log.exception("demo import failed (continuing without demos)")
        n = svc.repo.mark_interrupted_runs()
        if n:
            log.warning("marked %d run(s) interrupted by the previous shutdown", n)
        log.info("ForgeAI API ready (env=%s, llm=%s/%s)", settings.APP_ENV, settings.LLM_PROVIDER, settings.LLM_MODEL)
        yield
        svc.jobs.pool.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title="ForgeAI - The Agent That Builds Agents", version="1.0.0", lifespan=lifespan,
                  description="Autonomous agent factory: interview -> groundability -> generate -> evaluate -> optimise -> report.")
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=False,
        allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"],
    )
    limiter = RateLimiter(limit=60, window_s=60)  # writes only; reads (polling) are cheap
    heavy = RateLimiter(limit=10, window_s=3600)
    heavy_paths = ("/api/agents/create", "/api/interview/start")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        client = request.headers.get("x-forwarded-for", request.client.host if request.client else "anon").split(",")[0].strip()
        is_post = request.method == "POST"
        if is_post and (not limiter.allow(client) or (request.url.path in heavy_paths and not heavy.allow(client))):
            return JSONResponse(status_code=429, content={"error": {"code": "rate_limited", "message": "Too many requests; try again later.", "details": {}}})
        timeout = settings.REQUEST_TIMEOUT_S * (3 if request.url.path.endswith("/chat") or "upload" in request.url.path else 1)
        try:
            return await asyncio.wait_for(call_next(request), timeout=timeout)
        except asyncio.TimeoutError:
            return JSONResponse(status_code=504, content={"error": {"code": "timeout", "message": f"Request exceeded {timeout:.0f}s.", "details": {}}})

    @app.exception_handler(ForgeError)
    async def forge_error(_: Request, exc: ForgeError):
        details = {k: v for k, v in exc.details.items() if k in ("errors", "error", "status")}
        return JSONResponse(status_code=exc.status_code, content={"error": {"code": exc.code, "message": exc.message, "details": details}})

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        errs = [{"loc": ".".join(str(x) for x in e.get("loc", ())), "msg": e.get("msg")} for e in exc.errors()[:10]]
        return JSONResponse(status_code=422, content={"error": {"code": "invalid_request", "message": "Request validation failed", "details": {"errors": errs}}})

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        log.exception("unhandled error")
        return JSONResponse(status_code=500, content={"error": {"code": "internal_error", "message": "Internal server error", "details": {}}})

    app.include_router(router)
    return app


app = create_app()
