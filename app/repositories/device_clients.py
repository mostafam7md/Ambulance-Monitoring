from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DeviceClient


class SqlDeviceClientRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, client: DeviceClient) -> DeviceClient:
        self._s.add(client)
        await self._s.flush()
        return client

    async def get_by_client_id(self, client_id: str) -> DeviceClient | None:
        return await self._s.scalar(select(DeviceClient).where(DeviceClient.client_id == client_id))

    async def list_all(self) -> Sequence[DeviceClient]:
        return (await self._s.scalars(select(DeviceClient).order_by(DeviceClient.id))).all()

    async def revoke(self, client_id: str, at: datetime) -> bool:
        result = await self._s.execute(
            update(DeviceClient)
            .where(DeviceClient.client_id == client_id, DeviceClient.is_active.is_(True))
            .values(is_active=False, revoked_at=at)
        )
        return result.rowcount > 0

    async def touch_last_used(self, client_id: str, at: datetime) -> None:
        await self._s.execute(
            update(DeviceClient).where(DeviceClient.client_id == client_id).values(last_used_at=at)
        )
