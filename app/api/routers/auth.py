import base64
import binascii
from typing import Annotated
from urllib.parse import unquote

from fastapi import APIRouter, Form, Request
from fastapi.responses import JSONResponse

from app.api.deps import AuthServiceDep
from app.core.errors import oauth_error
from app.core.limits import SlidingWindowLimiter
from app.schemas import TokenResponse
from app.services.errors import InvalidClientError

router = APIRouter(prefix="/auth", tags=["auth"])

# Global: a bridge needs ~1 token per 14 min; this caps argon2 work from a local flood.
_token_limiter = SlidingWindowLimiter(limit=10, window=10.0)


def _basic_credentials(request: Request) -> tuple[str, str] | None:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "basic" or not value:
        return None
    try:
        decoded = base64.b64decode(value.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        raise InvalidClientError from None
    cid, sep, secret = decoded.partition(":")
    if not sep:
        raise InvalidClientError
    return unquote(cid), unquote(secret)  # RFC 6749 §2.3.1: form-urlencoded before Basic


@router.post(
    "/token",
    response_model=TokenResponse,
    responses={429: {"description": "rate limited"}, 400: {"description": "invalid_request / unsupported_grant_type"}, 401: {"description": "invalid_client"}},
)
async def token(
    request: Request,
    auth: AuthServiceDep,
    grant_type: Annotated[str | None, Form()] = None,
    client_id: Annotated[str | None, Form()] = None,
    client_secret: Annotated[str | None, Form()] = None,
) -> JSONResponse:
    """OAuth2 client-credentials grant (form body or HTTP Basic). Returns a 15-minute device JWT."""
    if not _token_limiter.allow():
        return oauth_error(429, "slow_down", "too many token requests", headers={"Retry-After": "10"})
    if grant_type is None:
        return oauth_error(400, "invalid_request", "grant_type is required")
    if grant_type != "client_credentials":
        return oauth_error(400, "unsupported_grant_type")

    basic = _basic_credentials(request)
    if basic and (client_id or client_secret):
        return oauth_error(400, "invalid_request", "use either HTTP Basic or form credentials, not both")
    cid, secret = basic or (client_id, client_secret)
    if not cid or not secret:
        raise InvalidClientError

    access_token, expires_in, scopes = await auth.issue_for_client(cid, secret)
    body = TokenResponse(access_token=access_token, expires_in=expires_in, scope=" ".join(scopes))
    return JSONResponse(body.model_dump(), headers={"Cache-Control": "no-store", "Pragma": "no-cache"})
