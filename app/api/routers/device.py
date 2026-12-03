from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response, status

from app.api.deps import IngestServiceDep, require_scope
from app.core.security import TokenClaims
from app.schemas import EcgBatchCreated, EcgBatchIn, MeasurementIn, MeasurementOut

router = APIRouter(prefix="/device", tags=["device"])

# Optional. The bridge sends one per reading; a retry with the same key returns the saved row (200).
IdempotencyKey = Annotated[
    str | None, Header(alias="Idempotency-Key", min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
]

_AUTH_RESPONSES = {401: {"description": "Missing / invalid / expired token or revoked client"},
                   403: {"description": "Token lacks the scope"}}


@router.post(
    "/measurements",
    status_code=status.HTTP_201_CREATED,
    response_model=MeasurementOut,
    responses={**_AUTH_RESPONSES, 200: {"description": "Replay of an already-saved Idempotency-Key"},
               409: {"description": "new_patient=true but the patient exists"}},
)
async def post_measurement(
    body: MeasurementIn,
    service: IngestServiceDep,
    response: Response,
    _: Annotated[TokenClaims, Depends(require_scope("measurements:write"))],
    idempotency_key: IdempotencyKey = None,
) -> MeasurementOut:
    row, created = await service.add_measurement(body, idempotency_key)
    if not created:
        response.status_code = status.HTTP_200_OK
    return row


@router.post("/ecg", status_code=status.HTTP_201_CREATED, response_model=EcgBatchCreated, responses=_AUTH_RESPONSES)
async def post_ecg(
    body: EcgBatchIn,
    service: IngestServiceDep,
    response: Response,
    _: Annotated[TokenClaims, Depends(require_scope("ecg:write"))],
    idempotency_key: IdempotencyKey = None,
) -> EcgBatchCreated:
    batch, created = await service.add_ecg(body, idempotency_key)
    if not created:
        response.status_code = status.HTTP_200_OK
    return EcgBatchCreated.model_validate(batch)
