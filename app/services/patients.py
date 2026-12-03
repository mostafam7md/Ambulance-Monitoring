from app.repositories.protocols import EcgRepository, MeasurementRepository, PatientRepository
from app.schemas import (
    EcgBatchOut,
    MeasurementOut,
    Page,
    PatientDetail,
    PatientInfo,
    PatientListItem,
    PatientUpdate,
)
from app.services.errors import PatientNotFoundError
from app.services.uow import UnitOfWork


class PatientService:
    """Read side for the frontend, plus the PATCH of patient info."""

    def __init__(
        self,
        patients: PatientRepository,
        measurements: MeasurementRepository,
        ecg: EcgRepository,
        uow: UnitOfWork,
    ) -> None:
        self._patients = patients
        self._measurements = measurements
        self._ecg = ecg
        self._uow = uow

    async def list(self, limit: int, offset: int) -> Page[PatientListItem]:
        # 2 queries: page with latest status per patient + count.
        items, total = await self._patients.list_with_status(limit, offset)
        return Page[PatientListItem](
            items=[PatientListItem(**i._asdict()) for i in items], total=total, limit=limit, offset=offset
        )

    async def detail(self, patient_id: int, limit: int, offset: int) -> PatientDetail:
        # 3 queries: patient + latest reading (one join), history page, history count.
        found = await self._patients.get_with_latest(patient_id)
        if found is None:
            raise PatientNotFoundError(patient_id)
        patient, latest = found
        history, total = await self._measurements.history(
            patient_id, latest.id if latest else None, limit, offset
        )
        return PatientDetail(
            **PatientInfo.model_validate(patient).model_dump(),
            current_measurement=MeasurementOut.model_validate(latest) if latest else None,
            patient_history=Page[MeasurementOut](
                items=[MeasurementOut.model_validate(m) for m in history], total=total, limit=limit, offset=offset
            ),
        )

    async def update(self, patient_id: int, data: PatientUpdate) -> PatientInfo:
        fields = data.model_dump(exclude_unset=True)  # omitted = unchanged, null = clear
        patient = await self._patients.update_info(patient_id, fields)
        if patient is None:
            raise PatientNotFoundError(patient_id)
        await self._uow.commit()
        return PatientInfo.model_validate(patient)

    async def ecg(self, patient_id: int, limit: int, offset: int) -> Page[EcgBatchOut]:
        # 2 queries normally; a 3rd only when the page is empty, to tell "no ECG yet" from "no patient".
        items, total = await self._ecg.page(patient_id, limit, offset)
        if total == 0 and await self._patients.get(patient_id) is None:
            raise PatientNotFoundError(patient_id)
        return Page[EcgBatchOut](
            items=[EcgBatchOut.model_validate(b) for b in items], total=total, limit=limit, offset=offset
        )

    async def current_measurement(self, patient_id: int) -> MeasurementOut | None:
        """For the WebSocket greeting. None if the patient is unknown or has no readings yet."""
        found = await self._patients.get_with_latest(patient_id)
        if found is None or found[1] is None:
            return None
        return MeasurementOut.model_validate(found[1])
