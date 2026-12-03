import math
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.services.errors import (
    AuthError,
    InvalidClientError,
    PatientConflictError,
    PatientNotFoundError,
    ScopeError,
)


def oauth_error(status: int, error: str, description: str | None = None, headers: dict | None = None) -> JSONResponse:
    body = {"error": error} | ({"error_description": description} if description else {})
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store", **(headers or {})})


def _json_safe(value: Any) -> Any:
    """422 bodies echo the input; NaN / Infinity would make the error response itself fail (500)."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"detail": _json_safe(jsonable_encoder(exc.errors()))}, status_code=422)

    @app.exception_handler(InvalidClientError)
    async def _invalid_client(_: Request, __: InvalidClientError) -> JSONResponse:
        return oauth_error(401, "invalid_client", headers={"WWW-Authenticate": 'Basic realm="device"'})

    @app.exception_handler(AuthError)
    async def _auth(_: Request, __: AuthError) -> JSONResponse:
        # Same answer for missing, malformed, expired and revoked: do not tell the caller which.
        return JSONResponse(
            {"detail": "invalid or missing device token"},
            status_code=401,
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        )

    @app.exception_handler(ScopeError)
    async def _scope(_: Request, exc: ScopeError) -> JSONResponse:
        return JSONResponse(
            {"detail": "insufficient_scope"},
            status_code=403,
            headers={"WWW-Authenticate": f'Bearer error="insufficient_scope", scope="{exc.args[0]}"'},
        )

    @app.exception_handler(PatientNotFoundError)
    async def _not_found(_: Request, exc: PatientNotFoundError) -> JSONResponse:
        return JSONResponse({"detail": str(exc), "patient_id": exc.patient_id}, status_code=404)

    @app.exception_handler(PatientConflictError)
    async def _conflict(_: Request, exc: PatientConflictError) -> JSONResponse:
        return JSONResponse({"detail": str(exc), "patient_id": exc.patient_id}, status_code=409)
