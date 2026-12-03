"""Device ingest rules over HTTP."""

import json

import pytest

from tests.conftest import MEASUREMENT

MEAS = "/api/v1/device/measurements"
ECG = "/api/v1/device/ecg"


def count(client, table: str, where: str = "") -> int:
    async def _q() -> int:
        from sqlalchemy import text
        from app.db.session import SessionLocal
        async with SessionLocal() as s:
            return (await s.execute(text(f"SELECT count(*) FROM {table} {where}"))).scalar_one()
    return client.portal.call(_q)


def test_measurement_saved(client, device_headers) -> None:
    r = client.post(MEAS, json=MEASUREMENT, headers=device_headers)
    assert r.status_code == 201
    body = r.json()
    assert body["patient_id"] == 1001 and body["received_at"].endswith("Z") and "request_id" not in body


def test_new_patient_then_duplicate_409_saves_nothing(client, device_headers, new_patient_id) -> None:
    body = {**MEASUREMENT, "patient_id": new_patient_id, "new_patient": True}
    assert client.post(MEAS, json=body, headers=device_headers).status_code == 201
    before = count(client, "measurements")
    r = client.post(MEAS, json={**body, "seq": 2}, headers=device_headers)
    assert r.status_code == 409 and r.json()["patient_id"] == new_patient_id
    assert count(client, "measurements") == before


def test_unknown_patient_auto_created(client, device_headers, new_patient_id) -> None:
    r = client.post(MEAS, json={**MEASUREMENT, "patient_id": new_patient_id}, headers=device_headers)
    assert r.status_code == 201
    assert count(client, "patients", f"WHERE id = {new_patient_id}") == 1


def test_null_hr_spo2_allowed(client, device_headers) -> None:
    r = client.post(MEAS, json={**MEASUREMENT, "hr": None, "spo2": None}, headers=device_headers)
    assert r.status_code == 201 and r.json()["hr"] is None


@pytest.mark.parametrize("t", [-127, 85.0])
def test_bad_temperature_422_nothing_saved(client, device_headers, t) -> None:
    before = count(client, "measurements")
    assert client.post(MEAS, json={**MEASUREMENT, "t": t}, headers=device_headers).status_code == 422
    assert count(client, "measurements") == before


@pytest.mark.parametrize("raw", ['"confidence": NaN', '"confidence": Infinity'])
def test_non_finite_json_is_422_not_500(client, device_headers, raw) -> None:
    content = json.dumps(MEASUREMENT).replace('"confidence": 0.93', raw)
    r = client.post(MEAS, content=content, headers={**device_headers, "Content-Type": "application/json"})
    assert r.status_code == 422


def test_huge_integer_is_422(client, device_headers) -> None:
    assert client.post(MEAS, json={**MEASUREMENT, "seq": 2**70}, headers=device_headers).status_code == 422


def test_idempotent_replay(client, device_headers, new_patient_id) -> None:
    headers = {**device_headers, "Idempotency-Key": f"pytest-key-{new_patient_id}"}
    body = {**MEASUREMENT, "patient_id": new_patient_id, "new_patient": True}
    first = client.post(MEAS, json=body, headers=headers)
    again = client.post(MEAS, json=body, headers=headers)
    assert (first.status_code, again.status_code) == (201, 200)  # not 409
    assert first.json()["id"] == again.json()["id"]
    assert count(client, "measurements", f"WHERE patient_id = {new_patient_id}") == 1


def test_bad_idempotency_key(client, device_headers) -> None:
    r = client.post(MEAS, json=MEASUREMENT, headers={**device_headers, "Idempotency-Key": "no spaces!"})
    assert r.status_code == 422


def test_ecg_auto_create_and_replay(client, device_headers, new_patient_id) -> None:
    body = {"patient_id": new_patient_id, "sample_rate": 250, "samples": [2048] * 250}
    headers = {**device_headers, "Idempotency-Key": f"pytest-ecg-{new_patient_id}"}
    r = client.post(ECG, json=body, headers=headers)
    assert r.status_code == 201 and "samples" not in r.json()
    assert client.post(ECG, json=body, headers=headers).status_code == 200
    assert count(client, "ecg_batches", f"WHERE patient_id = {new_patient_id}") == 1


def test_oversized_body_413_before_auth(client) -> None:
    assert client.post(ECG, content=b"x" * (300 * 1024), headers={"Content-Type": "application/json"}).status_code == 413
