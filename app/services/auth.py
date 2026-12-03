from datetime import timedelta

import anyio

from app.core.security import InvalidTokenError, TokenClaims, decode_token, issue_token, verify_secret
from app.db.types import utcnow
from app.repositories.protocols import DeviceClientRepository
from app.services.errors import AuthError, InvalidClientError, ScopeError
from app.services.uow import UnitOfWork


_argon2_limiter: anyio.CapacityLimiter | None = None


async def _verify_off_loop(secret_hash: str | None, secret: str) -> bool:
    """argon2 takes ~60 ms and ~64 MiB: run it in a worker thread, at most 2 at a time."""
    global _argon2_limiter
    if _argon2_limiter is None:
        _argon2_limiter = anyio.CapacityLimiter(2)
    return await anyio.to_thread.run_sync(verify_secret, secret_hash, secret, limiter=_argon2_limiter)


class AuthService:
    def __init__(self, clients: DeviceClientRepository, uow: UnitOfWork, jwt_key: str, ttl: timedelta) -> None:
        self._clients = clients
        self._uow = uow
        self._key = jwt_key
        self._ttl = ttl

    async def issue_for_client(self, client_id: str, client_secret: str) -> tuple[str, int, list[str]]:
        """Client-credentials grant. Returns (access_token, expires_in, scopes)."""
        client = await self._clients.get_by_client_id(client_id)
        # Always run argon2 verify (dummy hash if unknown) so timing does not reveal valid ids.
        ok = await _verify_off_loop(client.secret_hash if client else None, client_secret)
        if client is None or not ok or not client.is_active:
            raise InvalidClientError
        await self._clients.touch_last_used(client.client_id, utcnow())
        await self._uow.commit()
        token, expires_in = issue_token(client.client_id, client.scope_list, self._key, self._ttl)
        return token, expires_in, client.scope_list

    async def authorize(self, token: str, required_scope: str) -> TokenClaims:
        """Verify a device token, that the client is still active (immediate revoke) and the scope."""
        try:
            claims = decode_token(token, self._key)
        except InvalidTokenError as exc:
            raise AuthError("invalid_token") from exc
        client = await self._clients.get_by_client_id(claims.sub)
        if client is None or not client.is_active:
            raise AuthError("invalid_token")
        # Scope must be in both the token and the client's current scopes.
        if required_scope not in claims.scopes or required_scope not in client.scope_list:
            raise ScopeError(required_scope)
        return claims
