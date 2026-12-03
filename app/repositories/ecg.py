from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EcgBatch


class SqlEcgRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, batch: EcgBatch) -> EcgBatch:
        self._s.add(batch)
        await self._s.flush()
        return batch

    async def get_by_request_id(self, request_id: str) -> EcgBatch | None:
        return await self._s.scalar(select(EcgBatch).where(EcgBatch.request_id == request_id))

    async def page(self, patient_id: int, limit: int, offset: int) -> tuple[Sequence[EcgBatch], int]:
        where = EcgBatch.patient_id == patient_id
        stmt = select(EcgBatch).where(where).order_by(EcgBatch.id.desc()).limit(limit).offset(offset)
        items = (await self._s.scalars(stmt)).all()
        total = await self._s.scalar(select(func.count()).select_from(EcgBatch).where(where))
        return items, int(total or 0)
