"""Token endpoint and the auth / scope matrix over HTTP."""

import base64
import time
from datetime import timedelta

import jwt
import pytest

from tests.conftest import MEASUREMENT, token_for

TOKEN = "/api/v1/auth/token"
MEAS = "/api/v1/device/measurements"
ECG = "/api/v1/device/ecg"
ECG_BODY = {"patient_id": 1001, "sample_rate": 250, "samples": [2048] * 10}


def form(cid: str, secret: str) -> dict:
    return {"grant_type": "client_credentials", "client_id": cid, "client_secret": secret}


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_token_form(client, device) -> None:
    r = client.post(TOKEN, data=form(*device))
    body = r.json()
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert body["token_type"] == "bearer" and body["expires_in"] == 900
    assert body["scope"] == "measurements:write ecg:write"
    claims = jwt.decode(body["access_token"], options={"verify_signature": False})
    assert set(claims) == {"sub", "scope", "iat", "exp", "jti", "iss", "aud"}


def test_token_basic_auth(client, device) -> None:
    basic = base64.b64encode(f"{device[0]}:{device[1]}".encode()).decode()
    r = client.post(TOKEN, data={"grant_type": "client_credentials"}, headers={"Authorization": f"Basic {basic}"})
    assert r.status_code == 200


@pytest.mark.parametrize(
    "data,status,error",
    [
        ({"grant_type": "client_credentials", "client_id": "dev_nope", "client_secret": "x"}, 401, "invalid_client"),
        ({"grant_type": "client_credentials"}, 401, "invalid_client"),
        ({"grant_type": "password", "client_id": "a", "client_secret": "b"}, 400, "unsupported_grant_type"),
        ({}, 400, "invalid_request"),
    ],
)
def test_token_errors(client, data, status, error) -> None:
    r = client.post(TOKEN, data=data)
    assert r.status_code == status and r.json()["error"] == error


def test_token_wrong_secret(client, device) -> None:
    assert client.post(TOKEN, data=form(device[0], "wrong")).status_code == 401


def test_token_rate_limited(client) -> None:
    codes = [client.post(TOKEN, data=form("dev_x", "y")).status_code for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[10:] == [429, 429]


# --- scope matrix: (token scopes) x (endpoint) -> expected status
@pytest.mark.parametrize(
    "scopes,path,body,expected",
    [
        (["measurements:write", "ecg:write"], MEAS, MEASUREMENT, 201),
        (["measurements:write", "ecg:write"], ECG, ECG_BODY, 201),
        (["measurements:write"], MEAS, MEASUREMENT, 201),
        (["measurements:write"], ECG, ECG_BODY, 403),
        (["ecg:write"], MEAS, MEASUREMENT, 403),
        (["ecg:write"], ECG, ECG_BODY, 201),
        ([], MEAS, MEASUREMENT, 403),
    ],
)
def test_scope_matrix(client, device, scopes, path, body, expected) -> None:
    r = client.post(path, json=body, headers=bearer(token_for(device[0], scopes)))
    assert r.status_code == expected, r.text


@pytest.mark.parametrize("path,body", [(MEAS, MEASUREMENT), (ECG, ECG_BODY)])
def test_bad_tokens_401(client, device, path, body) -> None:
    key_forged = jwt.encode({"sub": device[0], "scope": "measurements:write ecg:write", "iat": int(time.time()),
                             "exp": int(time.time()) + 60, "jti": "x", "iss": "ambulance-backend",
                             "aud": "device-api"}, "not-the-key-" * 4, algorithm="HS256")
    none_alg = jwt.encode({"sub": device[0], "scope": "measurements:write ecg:write"}, None, algorithm="none")
    expired = token_for(device[0], ["measurements:write", "ecg:write"], ttl=timedelta(seconds=-1))
    for headers in ({}, bearer("garbage"), bearer(key_forged), bearer(none_alg), bearer(expired),
                    {"Authorization": "Basic abc"}):
        r = client.post(path, json=body, headers=headers)
        assert r.status_code == 401, headers
        assert r.headers["www-authenticate"].startswith("Bearer")


def test_revocation_is_immediate(client, make_device) -> None:
    cid, secret = make_device()
    token = client.post(TOKEN, data=form(cid, secret)).json()["access_token"]
    assert client.post(MEAS, json=MEASUREMENT, headers=bearer(token)).status_code == 201

    async def _revoke() -> None:
        from app.db.session import SessionLocal
        from app.db.types import utcnow
        from app.repositories import SqlDeviceClientRepository
        async with SessionLocal() as s, s.begin():
            assert await SqlDeviceClientRepository(s).revoke(cid, utcnow())

    client.portal.call(_revoke)
    assert client.post(MEAS, json=MEASUREMENT, headers=bearer(token)).status_code == 401
    assert client.post(TOKEN, data=form(cid, secret)).status_code == 401


@pytest.mark.parametrize(
    "method,path",
    [("GET", "/api/v1/patients"), ("GET", "/api/v1/patients/1001"), ("PATCH", "/api/v1/patients/1001"),
     ("GET", "/api/v1/patients/1001/ecg")],
)
def test_device_token_blocked_on_frontend(client, device_headers, method, path) -> None:
    r = client.request(method, path, headers=device_headers, json={} if method == "PATCH" else None)
    assert r.status_code == 403
