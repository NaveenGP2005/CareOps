"""RFC 7807 `application/problem+json` error handlers."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from apps.core.incidents.errors import CareOpsDomainError
from careops_schemas import DataOrigin


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(CareOpsDomainError)
    async def domain_error_handler(request: Request, exc: CareOpsDomainError) -> JSONResponse:
        body = {
            "type": exc.error_type,
            "title": exc.title,
            "status": exc.status_code,
            "detail": exc.detail,
            "instance": str(request.url.path),
            "data_origin": DataOrigin.SYNTHETIC_TWIN.value,
            **exc.extra,
        }
        return JSONResponse(
            status_code=exc.status_code,
            content=body,
            media_type="application/problem+json",
        )

