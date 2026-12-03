from collections.abc import Mapping
from typing import Any

from sqlalchemy import case, func, insert, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.types import utcnow
from app.models import Measurement, Patient
from app.repositories.errors import PatientAlreadyExistsError
from app.repositories.protocols import PatientWithStatus

UPDATABLE_FIELDS = frozenset({"name", "age", "weight", "height"})

_SEVERITY = {"emergency": 0, "at_risk": 1, "normal": 2}


def _latest_id_subquery():
    return (
        select(Measurement.patient_id, func.max(Measurement.id).label("latest_id"))
        .group_by(Measurement.patient_id)
        .subquery("latest")
    )


class SqlPatientRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def get(self, patient_id: int) -> Patient | None:
        return await self._s.get(Patient, patient_id)

    async def create(self, patient_id: int) -> None:
        # Plain INSERT: the PK conflict is the existence check, so there is no race.
        # On conflict the caller must roll back (nothing from this request is saved → 409).
        try:
            await self._s.execute(insert(Patient).values(id=patient_id, created_at=utcnow()))
        except IntegrityError as exc:
            raise PatientAlreadyExistsError(patient_id) from exc

    async def ensure_exists(self, patient_id: int) -> None:
        stmt = (
            sqlite_insert(Patient)
            .values(id=patient_id, created_at=utcnow())
            .on_conflict_do_nothing(index_elements=[Patient.id])
        )
        await self._s.execute(stmt)

    async def update_info(self, patient_id: int, fields: Mapping[str, Any]) -> Patient | None:
        unknown = set(fields) - UPDATABLE_FIELDS
        if unknown:
            raise ValueError(f"not updatable: {sorted(unknown)}")
        patient = await self.get(patient_id)
        if patient is None:
            return None
        for key, value in fields.items():
            setattr(patient, key, value)
        await self._s.flush()
        return patient

    async def list_with_status(self, limit: int, offset: int) -> tuple[list[PatientWithStatus], int]:
        latest = _latest_id_subquery()
        severity = case(_SEVERITY, value=Measurement.status, else_=3)
        activity = func.coalesce(Measurement.received_at, Patient.created_at)
        stmt = (
            select(Patient.id, Patient.name, Patient.age, Measurement.status)
            .outerjoin(latest, latest.c.patient_id == Patient.id)
            .outerjoin(Measurement, Measurement.id == latest.c.latest_id)
            .order_by(severity, activity.desc(), Patient.id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._s.execute(stmt)).all()
        total = await self._s.scalar(select(func.count()).select_from(Patient))
        return [PatientWithStatus(*r) for r in rows], int(total or 0)

    async def get_with_latest(self, patient_id: int) -> tuple[Patient, Measurement | None] | None:
        latest_id = (
            select(func.max(Measurement.id)).where(Measurement.patient_id == patient_id).scalar_subquery()
        )
        stmt = (
            select(Patient, Measurement)
            .outerjoin(Measurement, Measurement.id == latest_id)
            .where(Patient.id == patient_id)
        )
        row = (await self._s.execute(stmt)).first()
        if row is None:
            return None
        return row[0], row[1]
