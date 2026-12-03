"""Live WebSocket channel and the broadcast after commit."""

import asyncio

import pytest
from starlette.websockets import WebSocketDisconnect

from app.realtime.manager import QUEUE_SIZE, ConnectionManager
from tests.conftest import MEASUREMENT

MEAS = "/api/v1/device/measurements"


def post(client, headers, **kw):
    r = client.post(MEAS, json={**MEASUREMENT, **kw}, headers=headers)
    assert r.status_code in (200, 201), r.text
    return r


def test_greeting_equals_current_measurement(client) -> None:
    with client.websocket_connect("/ws/patients/1003") as ws:
        assert ws.receive_json() == client.get("/api/v1/patients/1003").json()["current_measurement"]


def test_post_arrives_live(client, device_headers, new_patient_id) -> None:
    pid = new_patient_id
    post(client, device_headers, patient_id=pid, seq=1)
    with client.websocket_connect(f"/ws/patients/{pid}") as ws:
        greeting = ws.receive_json()
        r = post(client, device_headers, patient_id=pid, seq=2, status="emergency")
        live = ws.receive_json()
        assert live == r.json() and live["status"] == "emergency" and set(live) == set(greeting)


def test_unknown_patient_waits(client, device_headers, new_patient_id) -> None:
    with client.websocket_connect(f"/ws/patients/{new_patient_id}") as ws:
        post(client, device_headers, patient_id=new_patient_id, new_patient=True)
        assert ws.receive_json()["patient_id"] == new_patient_id


def test_replay_not_rebroadcast(client, device_headers, new_patient_id) -> None:
    pid = new_patient_id
    with client.websocket_connect(f"/ws/patients/{pid}") as ws:
        h = {**device_headers, "Idempotency-Key": f"ws-replay-{pid}"}
        post(client, h, patient_id=pid, seq=10)
        post(client, h, patient_id=pid, seq=10)          # 200 replay
        post(client, device_headers, patient_id=pid, seq=11)
        assert [ws.receive_json()["seq"], ws.receive_json()["seq"]] == [10, 11]


@pytest.mark.parametrize("commit_before_greeting", [True, False])
def test_reading_committed_while_connecting_delivered_once(client, device_headers, new_patient_id, monkeypatch,
                                                           commit_before_greeting) -> None:
    """A reading committed between subscribe and the greeting query (or right after it)
    must reach the client exactly once."""
    from app.api.routers import ws as ws_router
    from app.db.session import SessionLocal
    from app.repositories import SqlEcgRepository, SqlMeasurementRepository, SqlPatientRepository
    from app.schemas import MeasurementIn
    from app.services.ingest import IngestService

    pid = new_patient_id
    post(client, device_headers, patient_id=pid, seq=1)
    original = ws_router._current

    async def commit_one() -> None:
        async with SessionLocal() as s:
            svc = IngestService(SqlPatientRepository(s), SqlMeasurementRepository(s), SqlEcgRepository(s), s,
                                client.app.state.broadcaster)
            await svc.add_measurement(MeasurementIn.model_validate({**MEASUREMENT, "patient_id": pid, "seq": 2}))

    async def racing_current(patient_id: int):
        if commit_before_greeting:
            await commit_one()
            return await original(patient_id)
        current = await original(patient_id)
        await commit_one()
        return current

    monkeypatch.setattr(ws_router, "_current", racing_current)
    with client.websocket_connect(f"/ws/patients/{pid}") as ws:
        first = ws.receive_json()["seq"]
        post(client, device_headers, patient_id=pid, seq=3)
        received = [first, ws.receive_json()["seq"]]
        if not commit_before_greeting:
            received.append(ws.receive_json()["seq"])
    assert received == ([2, 3] if commit_before_greeting else [1, 2, 3])


def test_fan_out_and_isolation(client, device_headers, new_patient_id) -> None:
    a, b = new_patient_id, new_patient_id + 2000  # b stays outside the shared 8000-8999 range
    post(client, device_headers, patient_id=a)
    post(client, device_headers, patient_id=b)
    with client.websocket_connect(f"/ws/patients/{a}") as w1, client.websocket_connect(f"/ws/patients/{a}") as w2, \
            client.websocket_connect(f"/ws/patients/{b}") as other:
        for ws in (w1, w2, other):
            ws.receive_json()
        post(client, device_headers, patient_id=a, seq=77)
        post(client, device_headers, patient_id=b, seq=78)
        assert w1.receive_json()["seq"] == 77 and w2.receive_json()["seq"] == 77
        assert other.receive_json()["seq"] == 78


def test_subscribers_cleaned_up(client) -> None:
    with client.websocket_connect("/ws/patients/1001") as ws:
        ws.receive_json()
        assert client.app.state.broadcaster.subscriber_count(1001) >= 1
    assert client.app.state.broadcaster.subscriber_count(1001) == 0


@pytest.mark.parametrize("headers", [{"Authorization": "Bearer anything"}, {"Origin": "https://evil.example"}])
def test_handshake_rejected(client, headers) -> None:
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/patients/1001", headers=headers) as ws:
            ws.receive_json()
    assert exc.value.code == 1008


def test_allowed_origin_accepted(client) -> None:
    with client.websocket_connect("/ws/patients/1001", headers={"Origin": "https://localhost:5173"}) as ws:
        assert ws.receive_json()["patient_id"] == 1001


def test_slow_client_flagged_only_when_queue_full() -> None:
    async def run() -> tuple[bool, bool]:
        m = ConnectionManager()
        sub = m.subscribe(1)
        for i in range(QUEUE_SIZE):
            await m.publish(1, {"id": i})
        before = sub.overflowed.is_set()
        await m.publish(1, {"id": QUEUE_SIZE})
        return before, sub.overflowed.is_set()

    assert asyncio.run(run()) == (False, True)
