"""Small repository interfaces. Services depend on these, not on SQLAlchemy.

Repositories never commit; the caller (service / unit of work) owns the transaction.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, NamedTuple, Protocol

from app.models import DeviceClient, EcgBatch, Measurement, Patient


class PatientWithStatus(NamedTuple):
    id: int
    name: str | None
    age: int | None
    status: str | None


class PatientRepository(Protocol):
    async def get(self, patient_id: int) -> Patient | None: ...

    async def create(self, patient_id: int) -> None:
        """Plain INSERT. Raises PatientAlreadyExistsError on a PK conflict (caller rolls back)."""
        ...

    async def ensure_exists(self, patient_id: int) -> None:
        """INSERT … ON CONFLICT DO NOTHING."""
        ...

    async def update_info(self, patient_id: int, fields: Mapping[str, Any]) -> Patient | None: ...

    async def list_with_status(self, limit: int, offset: int) -> tuple[list[PatientWithStatus], int]:
        """One page ordered emergency → at_risk → normal → null, then newest activity; plus total."""
        ...

    async def get_with_latest(self, patient_id: int) -> tuple[Patient, Measurement | None] | None: ...


class MeasurementRepository(Protocol):
    async def add(self, measurement: Measurement) -> Measurement: ...

    async def get_by_request_id(self, request_id: str) -> Measurement | None: ...

    async def history(
        self, patient_id: int, before_id: int | None, limit: int, offset: int
    ) -> tuple[Sequence[Measurement], int]:
        """Newest → oldest, only rows with id < before_id (None = no history)."""
        ...


class EcgRepository(Protocol):
    async def add(self, batch: EcgBatch) -> EcgBatch: ...

    async def get_by_request_id(self, request_id: str) -> EcgBatch | None: ...

    async def page(self, patient_id: int, limit: int, offset: int) -> tuple[Sequence[EcgBatch], int]: ...


class DeviceClientRepository(Protocol):
    async def add(self, client: DeviceClient) -> DeviceClient: ...

    async def get_by_client_id(self, client_id: str) -> DeviceClient | None: ...

    async def list_all(self) -> Sequence[DeviceClient]: ...

    async def revoke(self, client_id: str, at: datetime) -> bool: ...

    async def touch_last_used(self, client_id: str, at: datetime) -> None: ...
