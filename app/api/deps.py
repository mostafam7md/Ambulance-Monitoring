from datetime import timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import TokenClaims
from app.db.session import get_session
from app.realtime.broadcaster import Broadcaster
from app.repositories import (
    SqlDeviceClientRepository,
    SqlEcgRepository,
    SqlMeasurementRepository,
    SqlPatientRepository,
)
from app.services.auth import AuthService
from app.services.errors import AuthError
from app.services.ingest import IngestService
from app.services.patients import PatientService

SessionDep = Annotated[AsyncSession, Depends(get_session)]

_bearer = HTTPBearer(auto_error=False, description="Device JWT from /api/v1/auth/token")


def get_auth_service(session: SessionDep) -> AuthService:
    settings = get_settings()
    return AuthService(
        SqlDeviceClientRepository(session),
        session,
        settings.require_jwt_secret(),
        timedelta(minutes=settings.jwt_ttl_minutes),
    )


def get_broadcaster(request: Request) -> Broadcaster:
    return request.app.state.broadcaster


def get_ingest_service(
    session: SessionDep, broadcaster: Annotated[Broadcaster, Depends(get_broadcaster)]
) -> IngestService:
    return IngestService(
        SqlPatientRepository(session),
        SqlMeasurementRepository(session),
        SqlEcgRepository(session),
        session,
        broadcaster,
    )


def get_patient_service(session: SessionDep) -> PatientService:
    return PatientService(
        SqlPatientRepository(session), SqlMeasurementRepository(session), SqlEcgRepository(session), session
    )


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]
PatientServiceDep = Annotated[PatientService, Depends(get_patient_service)]
IngestServiceDep = Annotated[IngestService, Depends(get_ingest_service)]


def require_scope(scope: str):
    """Device-route dependency: valid Bearer JWT, active client, and `scope` granted."""

    async def _dep(
        auth: AuthServiceDep,
        creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> TokenClaims:
        if creds is None or creds.scheme.lower() != "bearer":
            raise AuthError("missing_token")
        return await auth.authorize(creds.credentials, scope)

    return _dep


def has_bearer_token(authorization: str | None) -> bool:
    return bool(authorization) and authorization.strip().lower().startswith("bearer ")


async def reject_device_token(request: Request) -> None:
    """Frontend-route dependency. Frontend routes are open and never take a token;
    a request carrying a Bearer token is a device (bridge) and gets 403."""
    if has_bearer_token(request.headers.get("authorization")):
        raise HTTPException(status_code=403, detail="device tokens are not allowed on frontend routes")
