"""Secret hashing (argon2id) and device JWTs (HS256)."""

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import JWT_ALGORITHM, JWT_AUDIENCE, JWT_ISSUER
from app.db.types import utcnow

_hasher = PasswordHasher()  # argon2id with library defaults
# Verified against when the client_id is unknown, so both paths cost the same (no user enumeration by timing).
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(32))


def new_client_id() -> str:
    return "dev_" + secrets.token_hex(8)


def new_client_secret() -> str:
    return secrets.token_urlsafe(32)


def hash_secret(secret: str) -> str:
    return _hasher.hash(secret)


def verify_secret(secret_hash: str | None, secret: str) -> bool:
    try:
        return _hasher.verify(secret_hash or _DUMMY_HASH, secret) and secret_hash is not None
    except (VerificationError, InvalidHashError):
        return False


@dataclass(frozen=True)
class TokenClaims:
    sub: str  # client_id
    scopes: frozenset[str]
    jti: str
    exp: datetime


class InvalidTokenError(Exception):
    pass


def issue_token(client_id: str, scopes: list[str], key: str, ttl: timedelta) -> tuple[str, int]:
    now = utcnow()
    claims = {
        "sub": client_id,
        "scope": " ".join(scopes),
        "iat": now,
        "exp": now + ttl,
        "jti": uuid.uuid4().hex,
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
    }
    return jwt.encode(claims, key, algorithm=JWT_ALGORITHM), int(ttl.total_seconds())


def decode_token(token: str, key: str) -> TokenClaims:
    try:
        data = jwt.decode(
            token,
            key,
            algorithms=[JWT_ALGORITHM],  # pinned: no "none", no alg confusion
            audience=JWT_AUDIENCE,
            issuer=JWT_ISSUER,
            options={"require": ["sub", "scope", "exp", "iat", "jti", "iss", "aud"]},
        )
    except jwt.PyJWTError as exc:
        raise InvalidTokenError(str(exc)) from exc
    return TokenClaims(
        sub=data["sub"],
        scopes=frozenset(str(data["scope"]).split()),
        jti=data["jti"],
        exp=datetime.fromtimestamp(data["exp"], tz=utcnow().tzinfo),
    )
