"""Frontend REST endpoints, including the SQL query budget (no N+1)."""

import pytest

from tests.conftest import MEASUREMENT

SEVERITY = {"emergency": 0, "at_risk": 1, "normal": 2, None: 3}


def test_list_order_and_shape(client, count_queries) -> None:
    r = client.get("/api/v1/patients?limit=100")
    assert r.status_code == 200 and count_queries.count == 2
    page = r.json()
    assert set(page) == {"items", "total", "limit", "offset"}
    assert set(page["items"][0]) == {"id", "name", "age", "status"}
    ranks = [SEVERITY[i["status"]] for i in page["items"]]
    assert ranks == sorted(ranks)
    seeded = [i["id"] for i in page["items"] if i["id"] in (1001, 1002, 1003, 1004, 1005)]
    assert seeded[0] == 1003  # the only seeded emergency


def test_list_newest_activity_first_within_severity(client, device_headers, new_patient_id) -> None:
    older, newer = new_patient_id, new_patient_id + 2000  # newer stays outside the shared 8000-8999 range
    for pid in (older, newer):
        r = client.post("/api/v1/device/measurements", json={**MEASUREMENT, "patient_id": pid, "status": "at_risk"},
                        headers=device_headers)
        assert r.status_code == 201
    ids = [i["id"] for i in client.get("/api/v1/patients?limit=100").json()["items"]]
    assert ids.index(newer) < ids.index(older)


def test_list_paging(client) -> None:
    full = client.get("/api/v1/patients?limit=100").json()["items"]
    page = client.get("/api/v1/patients?limit=2&offset=1").json()
    assert page["items"] == full[1:3] and page["limit"] == 2 and page["offset"] == 1


@pytest.mark.parametrize("query", ["limit=0", "limit=101", "offset=-1", "limit=abc"])
def test_list_bad_paging(client, query) -> None:
    assert client.get(f"/api/v1/patients?{query}").status_code == 422


def test_detail_current_history_and_queries(client, count_queries) -> None:
    r = client.get("/api/v1/patients/1004")
    assert r.status_code == 200 and count_queries.count == 3
    d = r.json()
    assert d["name"] == "Ibrahim Yusuf"
    current, items = d["current_measurement"], d["patient_history"]["items"]
    ids = [h["id"] for h in items]
    assert current["id"] not in ids and all(i < current["id"] for i in ids) and ids == sorted(ids, reverse=True)
    assert all(h["status"] for h in items)
    falls = [h for h in items if h["fall"] == 1]
    assert len(falls) == 1 and falls[0]["status"] == "emergency" and falls[0]["az"] == 27.5


def test_detail_history_paging(client) -> None:
    h = client.get("/api/v1/patients/1004?limit=2&offset=1").json()["patient_history"]
    assert len(h["items"]) == 2 and h["total"] == 4 and h["limit"] == 2 and h["offset"] == 1


def test_detail_patient_without_readings(client, device_headers, new_patient_id) -> None:
    client.post("/api/v1/device/ecg", json={"patient_id": new_patient_id, "sample_rate": 250, "samples": [1]},
                headers=device_headers)  # ECG auto-creates the patient, no measurement
    d = client.get(f"/api/v1/patients/{new_patient_id}").json()
    assert d["current_measurement"] is None and d["patient_history"]["total"] == 0
    listed = client.get("/api/v1/patients?limit=100").json()["items"]
    assert next(i for i in listed if i["id"] == new_patient_id)["status"] is None


def test_detail_404_and_422(client) -> None:
    assert client.get("/api/v1/patients/999999").status_code == 404
    assert client.get("/api/v1/patients/0").status_code == 422


def test_patch_rules(client, device_headers, new_patient_id) -> None:
    pid = new_patient_id
    client.post("/api/v1/device/measurements", json={**MEASUREMENT, "patient_id": pid}, headers=device_headers)
    url = f"/api/v1/patients/{pid}"
    r = client.patch(url, json={"name": "Test Person", "age": 50, "weight": 70.5, "height": 170})
    assert r.status_code == 200 and r.json()["name"] == "Test Person"
    assert set(r.json()) == {"id", "name", "age", "weight", "height", "created_at"}
    r = client.patch(url, json={"weight": 71})
    assert r.json()["weight"] == 71 and r.json()["name"] == "Test Person"   # omitted = unchanged
    r = client.patch(url, json={"name": None})
    assert r.json()["name"] is None and r.json()["age"] == 50               # null = cleared
    assert client.get(url).json()["name"] is None                           # persisted
    assert client.patch(url, json={}).status_code == 200


@pytest.mark.parametrize("body", [{"status": "normal"}, {"age": "old"}, {"name": "x" * 201}])
def test_patch_422(client, body) -> None:
    assert client.patch("/api/v1/patients/1001", json=body).status_code == 422


def test_patch_nan_422(client) -> None:
    r = client.patch("/api/v1/patients/1001", content='{"weight": NaN}', headers={"Content-Type": "application/json"})
    assert r.status_code == 422


def test_patch_404(client) -> None:
    assert client.patch("/api/v1/patients/999999", json={"age": 1}).status_code == 404


def test_ecg_page_and_queries(client, count_queries) -> None:
    r = client.get("/api/v1/patients/1003/ecg")  # no test writes ECG for 1003
    assert r.status_code == 200 and count_queries.count == 2
    batch = r.json()["items"][0]
    assert batch["sample_rate"] == 250 and len(batch["samples"]) == 250


def test_ecg_flat_line_for_electrode_off(client) -> None:
    assert set(client.get("/api/v1/patients/1002/ecg").json()["items"][0]["samples"]) == {2048}


def test_ecg_404(client) -> None:
    assert client.get("/api/v1/patients/999999/ecg").status_code == 404


def test_cors(client) -> None:
    ok = client.options("/api/v1/patients", headers={"Origin": "https://localhost:5173",
                                                     "Access-Control-Request-Method": "PATCH"})
    assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == "https://localhost:5173"
    other = client.get("/api/v1/patients", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in other.headers
