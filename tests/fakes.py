"""In-memory fakes for the repository / unit-of-work / broadcaster Protocols.

They let the service rules be tested without SQLite, which is what the Protocols are for.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from itertools import count
from typing import Any

from app.models import DeviceClient, EcgBatch, Measurement, Patient
from app.repositories.errors import PatientAlreadyExistsError
from app.repositories.protocols import PatientWithStatus


class FakeDB:
    """Shared state with commit / rollback snapshots."""

    def __init__(self) -> None:
        self.patients: dict[int, Patient] = {}
        self.measurements: list[Measurement] = []
        self.ecg: list[EcgBatch] = []
        self.clients: dict[str, DeviceClient] = {}
        self._ids = count(1)
        self.commits = 0
        self.rollbacks = 0
        self._snapshot = self._take()

    def _take(self) -> tuple:
        return dict(self.patients), list(self.measurements), list(self.ecg)

    def next_id(self) -> int:
        return next(self._ids)

    async def commit(self) -> None:
        self.commits += 1
        self._snapshot = self._take()

    async def rollback(self) -> None:
        self.rollbacks += 1
        self.patients, self.measurements, self.ecg = (dict(self._snapshot[0]), list(self._snapshot[1]),
                                                      list(self._snapshot[2]))


class FakePatients:
    def __init__(self, db: FakeDB) -> None:
        self.db = db

    async def get(self, patient_id: int) -> Patient | None:
        return self.db.patients.get(patient_id)

    async def create(self, patient_id: int) -> None:
        if patient_id in self.db.patients:
            raise PatientAlreadyExistsError(patient_id)
        self.db.patients[patient_id] = Patient(id=patient_id, created_at=datetime.now(UTC))

    async def ensure_exists(self, patient_id: int) -> None:
        if patient_id not in self.db.patients:
            await self.create(patient_id)

    async def update_info(self, patient_id: int, fields: Mapping[str, Any]) -> Patient | None:
        p = self.db.patients.get(patient_id)
        if p is not None:
            for k, v in fields.items():
                setattr(p, k, v)
        return p

    async def list_with_status(self, limit: int, offset: int):
        rows = [PatientWithStatus(p.id, p.name, p.age, None) for p in self.db.patients.values()]
        return rows[offset:offset + limit], len(rows)

    async def get_with_latest(self, patient_id: int):
        p = self.db.patients.get(patient_id)
        if p is None:
            return None
        mine = [m for m in self.db.measurements if m.patient_id == patient_id]
        return p, (max(mine, key=lambda m: m.id) if mine else None)


class FakeMeasurements:
    def __init__(self, db: FakeDB) -> None:
        self.db = db

    async def add(self, m: Measurement) -> Measurement:
        m.id = self.db.next_id()
        m.received_at = datetime.now(UTC)
        self.db.measurements.append(m)
        return m

    async def get_by_request_id(self, request_id: str) -> Measurement | None:
        return next((m for m in self.db.measurements if m.request_id == request_id), None)

    async def history(self, patient_id, before_id, limit, offset):
        if before_id is None:
            return [], 0
        rows = sorted((m for m in self.db.measurements if m.patient_id == patient_id and m.id < before_id),
                      key=lambda m: m.id, reverse=True)
        return rows[offset:offset + limit], len(rows)


class FakeEcg:
    def __init__(self, db: FakeDB) -> None:
        self.db = db

    async def add(self, b: EcgBatch) -> EcgBatch:
        b.id = self.db.next_id()
        b.received_at = datetime.now(UTC)
        self.db.ecg.append(b)
        return b

    async def get_by_request_id(self, request_id: str) -> EcgBatch | None:
        return next((b for b in self.db.ecg if b.request_id == request_id), None)

    async def page(self, patient_id, limit, offset):
        rows = [b for b in reversed(self.db.ecg) if b.patient_id == patient_id]
        return rows[offset:offset + limit], len(rows)


class FakeClients:
    def __init__(self, db: FakeDB) -> None:
        self.db = db
        self.touched: list[str] = []

    async def add(self, c: DeviceClient) -> DeviceClient:
        self.db.clients[c.client_id] = c
        return c

    async def get_by_client_id(self, client_id: str) -> DeviceClient | None:
        return self.db.clients.get(client_id)

    async def list_all(self):
        return list(self.db.clients.values())

    async def revoke(self, client_id: str, at: datetime) -> bool:
        c = self.db.clients.get(client_id)
        if c is None or not c.is_active:
            return False
        c.is_active, c.revoked_at = False, at
        return True

    async def touch_last_used(self, client_id: str, at: datetime) -> None:
        self.touched.append(client_id)


class RecordingBroadcaster:
    def __init__(self, fail: bool = False, db: FakeDB | None = None) -> None:
        self.messages: list[tuple[int, dict]] = []
        self.commits_at_publish: list[int] = []
        self.fail = fail
        self.db = db

    async def publish(self, patient_id: int, message: dict) -> None:
        if self.db is not None:
            self.commits_at_publish.append(self.db.commits)
        if self.fail:
            raise RuntimeError("socket exploded")
        self.messages.append((patient_id, message))
