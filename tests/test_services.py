"""Business rules, tested against in-memory fakes of the repository Protocols."""

from datetime import timedelta

import pytest

from app.core.security import hash_secret, issue_token
from app.models import DeviceClient
from app.schemas import EcgBatchIn, MeasurementIn, PatientUpdate
from app.services.auth import AuthService
from app.services.errors import AuthError, InvalidClientError, PatientConflictError, PatientNotFoundError, ScopeError
from app.services.ingest import IngestService
from app.services.patients import PatientService
from tests.conftest import MEASUREMENT
from tests.fakes import FakeClients, FakeDB, FakeEcg, FakeMeasurements, FakePatients, RecordingBroadcaster

pytestmark = pytest.mark.anyio
KEY = "k" * 40


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def ingest(db: FakeDB, broadcaster=None) -> IngestService:
    return IngestService(FakePatients(db), FakeMeasurements(db), FakeEcg(db), db,
                         broadcaster or RecordingBroadcaster())


def m(**kw) -> MeasurementIn:
    return MeasurementIn.model_validate({**MEASUREMENT, **kw})


# ---------------- ingest
async def test_new_patient_created_and_broadcast_after_commit() -> None:
    db = FakeDB()
    bc = RecordingBroadcaster(db=db)
    out, created = await ingest(db, bc).add_measurement(m(patient_id=5, new_patient=True))
    assert created and 5 in db.patients and db.commits == 1
    assert bc.messages == [(5, out.model_dump(mode="json"))]
    assert bc.commits_at_publish == [1]  # published only after the commit


async def test_conflict_is_not_broadcast() -> None:
    db = FakeDB()
    bc = RecordingBroadcaster(db=db)
    await ingest(db, bc).add_measurement(m(patient_id=5, new_patient=True))
    with pytest.raises(PatientConflictError):
        await ingest(db, bc).add_measurement(m(patient_id=5, new_patient=True))
    assert len(bc.messages) == 1


async def test_new_patient_conflict_saves_nothing() -> None:
    db = FakeDB()
    await ingest(db).add_measurement(m(patient_id=5, new_patient=True))
    with pytest.raises(PatientConflictError):
        await ingest(db).add_measurement(m(patient_id=5, new_patient=True, seq=2))
    assert len(db.measurements) == 1 and db.rollbacks == 1


async def test_existing_flag_auto_creates_unknown_patient() -> None:
    db = FakeDB()
    await ingest(db).add_measurement(m(patient_id=77, new_patient=False))
    assert 77 in db.patients and len(db.measurements) == 1


async def test_broadcast_failure_does_not_fail_post() -> None:
    db = FakeDB()
    out, created = await ingest(db, RecordingBroadcaster(fail=True)).add_measurement(m())
    assert created and db.commits == 1 and out.id


async def test_idempotent_replay_returns_same_row_without_broadcast() -> None:
    db, bc = FakeDB(), RecordingBroadcaster()
    svc = ingest(db, bc)
    first, c1 = await svc.add_measurement(m(patient_id=9, new_patient=True), "key-123456")
    again, c2 = await svc.add_measurement(m(patient_id=9, new_patient=True), "key-123456")
    assert (c1, c2) == (True, False) and first.id == again.id
    assert len(db.measurements) == 1 and len(bc.messages) == 1


async def test_ecg_auto_creates_and_is_idempotent() -> None:
    db = FakeDB()
    body = EcgBatchIn(patient_id=31, sample_rate=250, samples=[1, 2, 3])
    b1, c1 = await ingest(db).add_ecg(body, "ecg-key-0001")
    b2, c2 = await ingest(db).add_ecg(body, "ecg-key-0001")
    assert 31 in db.patients and c1 and not c2 and b1.id == b2.id and len(db.ecg) == 1


# ---------------- patients
def patients(db: FakeDB) -> PatientService:
    return PatientService(FakePatients(db), FakeMeasurements(db), FakeEcg(db), db)


async def test_detail_current_and_history_exclude_current() -> None:
    db = FakeDB()
    for seq in range(4):
        await ingest(db).add_measurement(m(patient_id=3, seq=seq))
    d = await patients(db).detail(3, limit=2, offset=0)
    assert d.current_measurement.seq == 3
    assert [h.seq for h in d.patient_history.items] == [2, 1] and d.patient_history.total == 3


async def test_detail_without_readings() -> None:
    db = FakeDB()
    await FakePatients(db).create(4)
    d = await patients(db).detail(4, 20, 0)
    assert d.current_measurement is None and d.patient_history.total == 0


@pytest.mark.parametrize("call", ["detail", "update", "ecg"])
async def test_unknown_patient_404(call: str) -> None:
    svc = patients(FakeDB())
    with pytest.raises(PatientNotFoundError):
        if call == "update":
            await svc.update(1, PatientUpdate())
        else:
            await getattr(svc, call)(1, 20, 0)


async def test_patch_omitted_unchanged_null_clears() -> None:
    db = FakeDB()
    await FakePatients(db).create(6)
    svc = patients(db)
    await svc.update(6, PatientUpdate(name="A", age=40))
    out = await svc.update(6, PatientUpdate.model_validate({"name": None}))
    assert out.name is None and out.age == 40


# ---------------- auth
def auth(db: FakeDB) -> AuthService:
    return AuthService(FakeClients(db), db, KEY, timedelta(minutes=15))


async def add_client(db: FakeDB, scopes="measurements:write ecg:write", active=True) -> None:
    db.clients["dev_a"] = DeviceClient(client_id="dev_a", name="x", secret_hash=hash_secret("s3cret"),
                                       scopes=scopes, is_active=active)


async def test_issue_token_and_authorize() -> None:
    db = FakeDB()
    await add_client(db)
    token, expires_in, scopes = await auth(db).issue_for_client("dev_a", "s3cret")
    assert expires_in == 900 and scopes == ["measurements:write", "ecg:write"]
    assert (await auth(db).authorize(token, "ecg:write")).sub == "dev_a"


@pytest.mark.parametrize("cid,secret,active", [("dev_a", "wrong", True), ("dev_zz", "s3cret", True),
                                               ("dev_a", "s3cret", False)])
async def test_invalid_client(cid: str, secret: str, active: bool) -> None:
    db = FakeDB()
    await add_client(db, active=active)
    with pytest.raises(InvalidClientError):
        await auth(db).issue_for_client(cid, secret)


async def test_revoked_client_token_rejected_immediately() -> None:
    db = FakeDB()
    await add_client(db)
    token = issue_token("dev_a", ["measurements:write"], KEY, timedelta(minutes=5))[0]
    db.clients["dev_a"].is_active = False
    with pytest.raises(AuthError):
        await auth(db).authorize(token, "measurements:write")


async def test_scope_must_be_in_token_and_in_client() -> None:
    db = FakeDB()
    await add_client(db, scopes="ecg:write")  # client lost measurements scope after the token was issued
    token = issue_token("dev_a", ["measurements:write", "ecg:write"], KEY, timedelta(minutes=5))[0]
    with pytest.raises(ScopeError):
        await auth(db).authorize(token, "measurements:write")
