# Ambulance Patient Monitoring Backend — Plan

> Status: **All 4 phases implemented (2026-12-02).** All open questions are answered (section 8).
> Date: 2026-12-01

## 1. Goal

A small local backend that stores ESP model predictions and sensor readings for ambulance patients, so the hospital can prepare early (operating room, drugs, etc.), and serves them to a frontend in real time.

```
Sensors ──▶ ESP32 (runs model → status)
              │  USB cable (JSON lines over serial)
              ▼
        Serial bridge (Python, same PC)  ── holds client_id / client_secret
              │  HTTPS + Bearer JWT  (POST only)
              ▼
        FastAPI ──▶ SQLite
              │
              ├── WS  /ws/patients/{id}                      (live, per patient)
              └── GET /api/v1/patients, /api/v1/patients/{id} (fallback if WS fails)
                        ▲
                     Frontend (same PC, open, backend bound to 127.0.0.1)
```

## 2. Decisions already made (by you)

| Topic | Decision |
|---|---|
| Framework / DB | FastAPI + SQLite, **SQLAlchemy 2 async** (aiosqlite) + Alembic |
| ESP → backend | ESP writes JSON lines on USB serial → **Python serial bridge** POSTs to FastAPI |
| Credentials owner | **Bridge** holds `client_id` / `client_secret`; the ESP firmware holds no secrets |
| Device auth | **OAuth2 client-credentials**: `POST /auth/token` → short-lived JWT with write scope |
| Device permissions | Device can only POST; GET / WS with a device token → **403** |
| Encryption | **TLS**: FastAPI served over HTTPS locally; bridge verifies the cert |
| Device credentials | Created by a **CLI command**; secret printed once, only its hash stored |
| Frontend auth | **Open on localhost** (no login) |
| Patient link | ESP always sends `patient_id` (**integer**) + `new_patient` (bool) |
| `new_patient=true`, id exists | **409**, nothing saved |
| `new_patient=false`, id missing | **Auto-create** patient, save the measurement |
| Patient info | `name, age, weight, height` **nullable**; filled by frontend via `PATCH /patients/{id}` |
| Invalid values | Temperature `-127` or `85.0` → **422** (reject). `hr`/`spo2` = `null` (no finger) is **allowed** |
| Extra stored data | Network metadata (`seq, ch, rate, rssi`), model **confidence**, **ECG waveform** |
| ECG | Separate device POST + separate frontend GET; stored **one row per batch** (JSON array) |
| Patients list | **Paginated**; returns `id, name, age, status` |
| Patient history | **Paginated**, newest → oldest, **excludes the latest** measurement |
| WebSocket | **Per-patient** channel `/ws/patients/{id}` |

## 3. Data model

**patients**

| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | Sent by the ESP (not autoincrement) |
| name | TEXT NULL | Set via PATCH |
| age | INTEGER NULL | |
| weight | REAL NULL | kg |
| height | REAL NULL | cm |
| created_at | DATETIME | server time |

**measurements** (patients 1 — M measurements)

| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK autoincrement | also used for "newest first" ordering |
| patient_id | FK → patients.id | |
| t | REAL | °C; `-127` and `85.0` rejected |
| ax, ay, az | REAL | m/s² |
| fall | INTEGER 0/1 | |
| hr | INTEGER NULL | bpm |
| spo2 | INTEGER NULL | % |
| ecg_lo | INTEGER 0/1 | 1 = electrode off |
| status | TEXT | `normal` / `at_risk` / `emergency` (CHECK) |
| confidence | REAL | model score, 0–1 |
| seq, ch, rate, rssi | INTEGER | network metadata |
| received_at | DATETIME | server receive time (UTC) |

Validation: type checks only (no range limits), except the decided rules: reject a temperature of `-127` or `85.0`; `fall` and `ecg_lo` must be 0/1; `status` must be one of the three values.

Index: `(patient_id, id DESC)`. This serves both "latest per patient" and history paging.

**ecg_batches**: `id, patient_id (FK), received_at, sample_rate, samples (JSON array of ints 0–4095)`. Index: `(patient_id, id DESC)`.

**device_clients**: `id, client_id (unique), name, secret_hash, scopes, is_active, created_at, last_used_at, revoked_at`.

SQLite setup: `PRAGMA foreign_keys=ON` on every connection, WAL mode, `busy_timeout`.

## 4. Endpoints

### Device (bridge), Bearer JWT, POST only

| Method | Path | Purpose | Responses |
|---|---|---|---|
| POST | `/api/v1/auth/token` | client-credentials → JWT (15 min) | 200 / 401 `invalid_client` |
| POST | `/api/v1/device/measurements` | save reading + status | 201 / 401 / 403 / 409 / 422 |
| POST | `/api/v1/device/ecg` | save one ECG batch; unknown patient is auto-created | 201 / 401 / 403 / 422 |

Measurement body:
```json
{"patient_id":1001,"new_patient":false,"seq":1204,"t":36.6,"ax":0.12,"ay":-0.05,"az":9.78,
 "fall":0,"hr":72,"spo2":97,"ecg_lo":0,"ch":11,"rate":200,"rssi":-58,
 "status":"normal","confidence":0.93}
```

### Frontend (open, localhost)

| Method | Path | Returns |
|---|---|---|
| GET | `/api/v1/patients?limit=&offset=` | `{items:[{id,name,age,status}], total, limit, offset}`. `status` is the status of the latest measurement, or `null` if there is none. Order: emergency → at_risk → normal → null, then newest activity first |
| GET | `/api/v1/patients/{id}?limit=&offset=` | patient info + `current_measurement` (all sensor values + status) + `patient_history` (paged, newest → oldest, excludes current, each row has status) |
| PATCH | `/api/v1/patients/{id}` | updates `name, age, weight, height`. Omitted fields are unchanged; `null` clears the field |
| GET | `/api/v1/patients/{id}/ecg?limit=&offset=` | ECG batches |
| WS | `/ws/patients/{id}` | sends the current measurement as soon as the client connects, then each new one (same shape as `current_measurement`). An unknown id stays open and starts receiving once the patient exists |

Paging for all lists: default `limit=20`, max `100`.

`GET /patients/{id}` shape:
```json
{
  "id": 1001, "name": "Maria Lopez", "age": 58, "weight": 72, "height": 165,
  "current_measurement": { "t": 36.7, "ax": 0.1, "...": "...", "status": "normal", "received_at": "..." },
  "patient_history": { "items": [ { "...": "...", "status": "normal" } ], "total": 4, "limit": 20, "offset": 0 }
}
```

## 5. Design rules

**SOLID / layering**
```
app/
  main.py
  core/          config, security (JWT, require_scope), error handlers
  db/            engine, session, SQLite pragmas
  models/        SQLAlchemy models
  schemas/       Pydantic v2 in/out
  repositories/  SQL only (behind small Protocols)
  services/      business rules (new_patient logic, validation, broadcast)
  realtime/      WS connection manager (behind a Broadcaster Protocol)
  api/routers/   auth, device, patients, ws
cli.py           device create / list / revoke
seed.py
bridge/          serial bridge (separate .env, never holds the JWT signing key)
```
- Routers handle HTTP only. Services hold the business rules. Repositories hold the SQL.
- Services depend on Protocols, so the DB and the WS layer can be swapped and faked in tests.

**No N+1**
- `GET /patients` takes 2 queries: the page with the latest status per patient (one subquery, no stored `current_status` column), plus a count. Sorting by severity means the subquery runs for every patient before paging, which is fine at this scale.
- `GET /patients/{id}` takes 2–3 queries: patient + latest in one join, history page `WHERE id < latest_id`, plus a count.
- Relationships use `lazy="raise"`, so an accidental lazy load fails loudly. A test counts SQL statements per endpoint.

**POST measurement flow**
1. Pydantic validates the body; a bad temperature returns 422 before any DB work.
2. Patient step:
   - `new_patient=true`: plain INSERT. A primary-key conflict returns 409, so there is no race.
   - `new_patient=false`: `INSERT … ON CONFLICT DO NOTHING` (auto-create).
3. Insert the measurement, then commit.
4. **After commit**, push to `/ws/patients/{id}`. A WS failure never fails the POST.

**Security**
- JWT: HS256, signing key in backend `.env`, claims `sub, scope, exp, iat, jti`, lifetime **15 minutes**.
- `client_secret` is hashed with **argon2id**. Every device request also checks that the client is still active, so a revoke takes effect immediately.
- Backend binds to **127.0.0.1** only (the frontend runs on the same PC). The certificate is made with **mkcert**, so the browser trusts `https://` and `wss://`.
- Device token scopes are `measurements:write ecg:write` only.
- Frontend routes reject a device token with 403.
- Uvicorn runs with `--ssl-keyfile/--ssl-certfile`; the bridge uses `verify=<ca file>`.
- Secrets are never logged. Only `.env.example` is committed.
- **Known limit:** frontend routes are open, so the device block only applies when a device token is sent. It is not a barrier against another local program.

## 6. Phases

### Phase 1 — Foundation and data
- Project skeleton, config (`pydantic-settings`), async engine + SQLite pragmas.
- Models: `patients`, `measurements`, `ecg_batches`, `device_clients`; first Alembic migration.
- Pydantic schemas and repository Protocols with implementations.
- `seed.py`: 5 patients (table below). Idempotent and safe to rerun. Creates **no** device credentials.
- **Done when:** `alembic upgrade head` + `python seed.py` produce the 5 patients with their measurements and one ECG batch each.

### Phase 2 — Device ingest and security
- CLI: `device create | list | revoke` (secret shown once, hash stored).
- `POST /auth/token`, JWT issue/verify, `require_scope` dependency, device-token block on frontend routes.
- `POST /device/measurements` (409 / auto-create / 422 rules), `POST /device/ecg`.
- Local TLS cert and HTTPS run command.
- Serial bridge:
  - reads JSON lines and routes by a `type` field (`measurement` / `ecg`);
  - caches the token and refreshes it before expiry;
  - retries on network / 5xx errors; on 409 / 422 it drops the reading and logs it (no retry);
  - keeps unsent readings in a bounded in-memory queue while the backend is down;
  - reconnects on USB unplug.
- **Done when:** a fake serial line (or Postman) results in a saved row, and a device token gets 403 on GET.

### Phase 3 — Frontend API and WebSocket
- `GET /patients`, `GET /patients/{id}` (current + paged history), `PATCH /patients/{id}`, `GET /patients/{id}/ecg`.
- WS connection manager + `/ws/patients/{id}`; broadcast after commit.
- CORS for the frontend origin.
- **Done when:** a POST from the device shows up live on the WS. The GET endpoints return the same data with the query counts above.

### Phase 4 — Postman, tests and hand-over
- **Postman "Frontend" collection:**
  - folders: Patients (list, details, PATCH), ECG, Live (WebSocket request);
  - saved examples: 200, 404, and 422 for a bad PATCH.
- **Postman "ESP / Bridge" collection:**
  - a token request whose test script saves `access_token` to a collection variable;
  - measurement examples: normal, at_risk, emergency, new patient (201), duplicate new patient (409), temperature -127 (422), hr/spo2 null (201), no token (401), device calling GET (403);
  - an ECG batch example.
- Two environment files: a `.example` version with blank secrets is committed; the real one is git-ignored.
- Pytest: service rules, auth/scope matrix, SQL-count tests, WS broadcast.
- README: setup, cert generation, CLI, seed, run backend and bridge.
- **Done when:** both collections run green against a freshly seeded DB.

### Agents and models per phase (for implementation)

| Work | Agent / model |
|---|---|
| Models, repositories, services, endpoints (Phases 1–3) | Sonnet (implementation) |
| Security review of auth, TLS and the bridge (end of Phase 2) | Opus (review) |
| Seed data, Postman collections, README (Phase 4) | Haiku |
| Tests and final code review (Phase 4) | Sonnet + Opus review |

This plan was drafted with: Sonnet (data model and API analysis), Sonnet (security and bridge analysis), Haiku (Postman and seed outline), and Opus (combining the results).

## 7. Seed data (5 patients, 5 readings each, oldest → newest)

| id | Name | Age | kg | cm | Trend (t / hr / spo2 → status) |
|---|---|---|---|---|---|
| 1001 | Maria Lopez | 58 | 72 | 165 | Stable: 36.6–36.8 / 71–74 / 97–98 → normal; one reading with hr/spo2 = null |
| 1002 | Tomas Berg | 34 | 81 | 180 | Fever: 37.2 → 39.2 / 84 → 110 / 97 → 95 → normal then at_risk; one reading with `ecg_lo=1` |
| 1003 | Aiko Tanaka | 71 | 56 | 152 | Hypoxia: spo2 97 → 93 → 89 → 85 → 82 → normal, at_risk, emergency ×3 |
| 1004 | Ibrahim Yusuf | 46 | 90 | 178 | Fall: reading 3 has `fall=1` (az 27.5, ax 14.2, ay 6.1), hr 118 → emergency, then at_risk |
| 1005 | Priya Nair | 63 | 64 | 160 | Tachycardia: hr 76 → 88 → 98 → 108 → 116 → normal ×3, at_risk ×2 |

All readings use `rate=200`, `ch` 1/6/11 and `rssi` between -52 and -68. Readings are 5 minutes apart.

ECG: one synthetic 1-second batch (250 samples) per patient, built from a fixed random seed: baseline 2048 plus beats at the patient's hr. The `ecg_lo=1` patient gets a flat line.

## 8. Answered questions (2026-12-01)

All 19 are answered and the sections above reflect them.

| # | Question | Your answer |
|---|---|---|
| Q1 | Timestamp of a measurement | Server receive time (UTC) |
| Q2 | Status in the patients list for a patient with no measurements | `null` |
| Q3 | How `GET /patients` gets the latest status | Subquery per page (no stored column) |
| Q4 | Default / max page size | 20 / 100 |
| Q5 | Order of the patients list | Emergency first (emergency → at_risk → normal → null), then newest activity |
| Q6 | WS on connect | Send the current measurement right away |
| Q7 | WS for an unknown patient id | Accept and wait |
| Q8 | ECG POST for an unknown patient | Auto-create |
| Q9 | Bridge on 409 | Drop and log |
| Q10 | Bridge buffer when the backend is down | In memory (bounded) |
| Q11 | JWT lifetime | 15 minutes |
| Q12 | Secret hash | argon2id |
| Q13 | Revoking a device | Checked on every request (immediate) |
| Q14 | Where the frontend runs | Same PC, backend bound to 127.0.0.1 |
| Q15 | Local certificate | mkcert |
| Q16 | Confidence scale | 0–1 |
| Q17 | Range checks | Type checks only (plus the decided temperature, 0/1 and status rules) |
| Q18 | PATCH with `null` | Clears the field |
| Q19 | URL prefix | `/api/v1` (WS stays `/ws/patients/{id}`) |

## 9. Out of scope (unless you ask)
- Deleting patients.
- Frontend user login.
- MQTT (replaced by the serial bridge).
- `/api/metrics` (packet-loss stats).
- ESP firmware changes, apart from writing JSON lines with a `type` field.
