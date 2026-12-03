from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Measurement


class SqlMeasurementRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, measurement: Measurement) -> Measurement:
        self._s.add(measurement)
        await self._s.flush()
        return measurement

    async def get_by_request_id(self, request_id: str) -> Measurement | None:
        return await self._s.scalar(select(Measurement).where(Measurement.request_id == request_id))

    async def history(
        self, patient_id: int, before_id: int | None, limit: int, offset: int
    ) -> tuple[Sequence[Measurement], int]:
        if before_id is None:
            return [], 0
        where = (Measurement.patient_id == patient_id, Measurement.id < before_id)
        stmt = select(Measurement).where(*where).order_by(Measurement.id.desc()).limit(limit).offset(offset)
        items = (await self._s.scalars(stmt)).all()
        total = await self._s.scalar(select(func.count()).select_from(Measurement).where(*where))
        return items, int(total or 0)
