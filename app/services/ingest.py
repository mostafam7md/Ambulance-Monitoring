import logging

from app.models import EcgBatch, Measurement
from app.realtime.broadcaster import Broadcaster
from app.repositories.errors import PatientAlreadyExistsError
from app.repositories.protocols import EcgRepository, MeasurementRepository, PatientRepository
from app.schemas import EcgBatchIn, MeasurementIn, MeasurementOut
from app.services.errors import PatientConflictError
from app.services.uow import UnitOfWork

log = logging.getLogger(__name__)

_NOT_STORED = {"patient_id", "new_patient", "type"}


class IngestService:
    """Business rules for device data. Validation of values already happened in the schemas."""

    def __init__(
        self,
        patients: PatientRepository,
        measurements: MeasurementRepository,
        ecg: EcgRepository,
        uow: UnitOfWork,
        broadcaster: Broadcaster,
    ) -> None:
        self._patients = patients
        self._measurements = measurements
        self._ecg = ecg
        self._uow = uow
        self._broadcaster = broadcaster

    async def add_measurement(self, data: MeasurementIn, request_id: str | None = None) -> tuple[MeasurementOut, bool]:
        """Returns (row, created). created=False: a retry of an already-saved request_id (no rebroadcast)."""
        if request_id and (prev := await self._measurements.get_by_request_id(request_id)):
            return MeasurementOut.model_validate(prev), False

        if data.new_patient:
            try:
                await self._patients.create(data.patient_id)
            except PatientAlreadyExistsError as exc:
                await self._uow.rollback()  # nothing from this request is saved
                raise PatientConflictError(data.patient_id) from exc
        else:
            await self._patients.ensure_exists(data.patient_id)

        row = await self._measurements.add(
            Measurement(patient_id=data.patient_id, request_id=request_id, **data.model_dump(exclude=_NOT_STORED))
        )
        await self._uow.commit()
        out = MeasurementOut.model_validate(row)

        # After commit: a WS failure must never fail the POST.
        try:
            await self._broadcaster.publish(data.patient_id, out.model_dump(mode="json"))
        except Exception:
            log.exception("broadcast failed for patient %s", data.patient_id)
        return out, True

    async def add_ecg(self, data: EcgBatchIn, request_id: str | None = None) -> tuple[EcgBatch, bool]:
        if request_id and (prev := await self._ecg.get_by_request_id(request_id)):
            return prev, False
        await self._patients.ensure_exists(data.patient_id)
        batch = await self._ecg.add(EcgBatch(
            patient_id=data.patient_id, sample_rate=data.sample_rate, samples=data.samples, request_id=request_id,
        ))
        await self._uow.commit()
        return batch, True
