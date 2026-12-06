from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api import auth, chat, dashboard, repositories, webhooks
from app.core.config import get_settings
from app.core.errors import error_payload, install_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestInstrumentation, RequestSizeLimit
from app.database.session import init_db
from app.ingestion.errors import IngestionError
from app.security.auth import Database


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    init_db()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title="CodeAtlas API",
        description="Commit-aware repository indexing, source exploration, and contextual code intelligence.",
        version=settings.app_version,
        lifespan=lifespan,
    )
    install_error_handlers(application)

    @application.exception_handler(IngestionError)
    async def ingestion_failure(request: Request, exc: IngestionError) -> JSONResponse:
        return JSONResponse(
            error_payload(request, exc.status_code, exc.message), status_code=exc.status_code
        )

    @application.get("/api/health", tags=["service"])
    def health(db: Database) -> dict[str, str]:
        try:
            db.execute(text("SELECT 1"))
        except SQLAlchemyError as exc:
            raise HTTPException(503, "The database is unavailable") from exc
        return {"status": "ok", "version": settings.app_version}

    for router in (auth.router, repositories.router, dashboard.router, chat.router, webhooks.router):
        application.include_router(router, prefix="/api")
    if settings.static_dir:
        application.mount("/", StaticFiles(directory=settings.static_dir, html=True), name="frontend")
    application.add_middleware(RequestSizeLimit)
    application.add_middleware(RequestInstrumentation)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )
    return application


app = create_app()
