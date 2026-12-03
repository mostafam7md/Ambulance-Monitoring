"""Frontend routes (open on localhost). A request carrying a device token gets 403."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from app.api.deps import PatientServiceDep, reject_device_token
from app.core.config import get_settings
from app.schemas import EcgBatchOut, Page, PatientDetail, PatientInfo, PatientListItem, PatientUpdate

router = APIRouter(
    prefix="/patients",
    tags=["patients"],
    dependencies=[Depends(reject_device_token)],
    responses={403: {"description": "Device token sent to a frontend route"}},
)

_settings = get_settings()
LimitQ = Annotated[int, Query(ge=1, le=_settings.page_max_limit)]
OffsetQ = Annotated[int, Query(ge=0)]
PatientIdP = Annotated[int, Path(ge=1, le=2**63 - 1)]
_404 = {404: {"description": "Unknown patient id"}}


@router.get("", response_model=Page[PatientListItem])
async def list_patients(
    service: PatientServiceDep, limit: LimitQ = _settings.page_default_limit, offset: OffsetQ = 0
) -> Page[PatientListItem]:
    """Ordered emergency → at_risk → normal → no readings, then newest activity first."""
    return await service.list(limit, offset)


@router.get("/{patient_id}", response_model=PatientDetail, responses=_404)
async def get_patient(
    patient_id: PatientIdP,
    service: PatientServiceDep,
    limit: LimitQ = _settings.page_default_limit,
    offset: OffsetQ = 0,
) -> PatientDetail:
    """Patient info, the current (latest) measurement, and paged history (newest → oldest, without the current one).
    `limit` / `offset` page the history."""
    return await service.detail(patient_id, limit, offset)


@router.patch("/{patient_id}", response_model=PatientInfo, responses=_404)
async def update_patient(patient_id: PatientIdP, body: PatientUpdate, service: PatientServiceDep) -> PatientInfo:
    """Update name / age / weight / height. Omitted fields are unchanged; `null` clears a field."""
    return await service.update(patient_id, body)


@router.get("/{patient_id}/ecg", response_model=Page[EcgBatchOut], responses=_404)
async def get_patient_ecg(
    patient_id: PatientIdP,
    service: PatientServiceDep,
    limit: LimitQ = _settings.page_default_limit,
    offset: OffsetQ = 0,
) -> Page[EcgBatchOut]:
    """ECG batches, newest first."""
    return await service.ecg(patient_id, limit, offset)
