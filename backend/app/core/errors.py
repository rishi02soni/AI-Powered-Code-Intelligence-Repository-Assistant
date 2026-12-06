import logging
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

logger = logging.getLogger(__name__)


def error_payload(request: Request, status: int, message: str, details: list | None = None) -> dict:
    try:
        code = HTTPStatus(status).name.lower()
    except ValueError:
        code = "request_failed"
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details,
            "request_id": getattr(request.state, "request_id", None),
        }
    }


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else "Request failed"
        return JSONResponse(
            error_payload(request, exc.status_code, message),
            status_code=exc.status_code,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"field": ".".join(map(str, item["loc"])), "message": item["msg"], "type": item["type"]}
            for item in exc.errors()
        ]
        return JSONResponse(
            error_payload(request, 422, "Request validation failed", details), status_code=422
        )

    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "unhandled_request_error",
            extra={"request_id": getattr(request.state, "request_id", None), "error_type": type(exc).__name__},
        )
        headers = {"Cache-Control": "no-store"}
        if request_id := getattr(request.state, "request_id", None):
            headers["X-Request-ID"] = request_id
        return JSONResponse(
            error_payload(request, 500, "An internal error occurred"), status_code=500, headers=headers
        )
