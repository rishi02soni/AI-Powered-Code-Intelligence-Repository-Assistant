import logging
from time import perf_counter
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import error_payload
from app.ingestion.archive import MAX_ARCHIVE_BYTES
from app.ingestion.webhooks import MAX_WEBHOOK_BYTES

logger = logging.getLogger(__name__)


class RequestInstrumentation:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        started = perf_counter()
        status_code = 500

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
                if scope["path"].startswith("/api/"):
                    MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            if scope["path"].startswith("/api/"):
                logger.info(
                    "request_completed",
                    extra={
                        "request_id": request_id,
                        "method": scope["method"],
                        "route": getattr(scope.get("route"), "path", "(unmatched)"),
                        "status_code": status_code,
                        "duration_ms": round((perf_counter() - started) * 1000),
                    },
                )


class RequestSizeLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        if scope["path"].rstrip("/") == "/api/webhooks/github":
            limit = MAX_WEBHOOK_BYTES
        elif headers.get("content-type", "").lower().startswith("multipart/form-data"):
            limit = MAX_ARCHIVE_BYTES + 64 * 1024
        else:
            limit = 1024 * 1024
        try:
            declared_size = int(headers.get("content-length", "0"))
        except ValueError:
            declared_size = 0
        if declared_size > limit:
            payload = error_payload(Request(scope), 413, "Request body exceeds the size limit")
            await JSONResponse(payload, status_code=413)(scope, receive, send)
            return

        consumed_size = 0

        async def limited_receive() -> Message:
            nonlocal consumed_size
            message = await receive()
            if message["type"] == "http.request":
                consumed_size += len(message.get("body", b""))
                if consumed_size > limit:
                    raise HTTPException(413, "Request body exceeds the size limit")
            return message

        await self.app(scope, limited_receive, send)
