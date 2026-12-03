# Ambulance Patient Monitoring Backend

This is a local backend for ambulance patient data. It stores the sensor readings and model predictions (`normal` / `at_risk` / `emergency`) that an ESP32 sends from an ambulance. The hospital frontend reads them, and sees each new reading live, so staff can prepare before the patient arrives.

```
Sensors ──▶ ESP32 (runs the model)
              │  USB cable, one JSON object per line
              ▼
        Serial bridge (python -m bridge)   holds the device credentials
              │  HTTPS + 15-minute device token (POST only)
              ▼
        FastAPI on 127.0.0.1:8443 ──▶ SQLite
              ├── WS  /ws/patients/{id}            live, per patient
              └── GET /api/v1/patients[/{id}]      fallback, paged
                        ▲
                     Frontend (same PC, no login)
```

## Documentation

| Document | For |
|---|---|
| [docs/Getting-Started-Windows.pdf](docs/Getting-Started-Windows.pdf) | Setting up a new Windows PC step by step |
| [docs/Frontend-Developer-Guide.pdf](docs/Frontend-Developer-Guide.pdf) | The frontend developer |
| [docs/ESP-Developer-Guide.pdf](docs/ESP-Developer-Guide.pdf) | The ESP32 firmware developer |
| [docs/](docs/) Phase 1–4 PDFs | What each phase built and how it was verified |

The PDFs are built from the HTML in [docs/src/](docs/src/): `python docs/src/build.py` (needs `pip install playwright`).

## Requirements

- Windows 10/11 with PowerShell (Linux works too: use the `.sh` scripts and `.venv/bin/`).
- Python 3.12 or newer (developed on 3.14) and [uv](https://docs.astral.sh/uv/): `winget install astral-sh.uv`.
- `mkcert`, so browsers trust the local HTTPS certificate: `winget install FiloSottile.mkcert`.
- Optional: Postman, or Node.js to run the collections with newman.

All commands below run in PowerShell from the project folder. If PowerShell refuses to run the scripts, run once: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

## Setup

```powershell
uv venv .venv
uv pip install -p .venv -r requirements.txt          # backend
uv pip install -p .venv -r bridge/requirements.txt   # bridge (same PC)
uv pip install -p .venv -r requirements-dev.txt      # tests (optional)

Copy-Item .env.example .env
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
# paste the printed value after JWT_SECRET= in .env (the API will not start without it)
```

`.env` settings:

| Variable | Default | Meaning |
|---|---|---|
| `JWT_SECRET` | none (required) | Signs device tokens. At least 32 characters. Never share it with the bridge. |
| `DATABASE_URL` | `sqlite+aiosqlite:///./data/app.db` | Database file. |
| `JWT_TTL_MINUTES` | `15` | Device token lifetime. |
| `CORS_ORIGINS` | http and https on `localhost:5173` and `localhost:3000` | JSON list of frontend origins. These origins are allowed for CORS and for the WebSocket. |

## Certificate (HTTPS / WSS)

```powershell
scripts\gen-cert.ps1     # writes certs\localhost.pem, certs\localhost-key.pem, certs\ca.pem
```

- **With mkcert installed,** the script runs `mkcert -install` (Windows asks you to confirm the new certificate authority). The browser, Postman and the bridge then all trust the certificate.
- **Without mkcert,** the script falls back to an openssl CA (openssl comes with Git for Windows). The bridge trusts it, but the browser does not.
- **After regenerating,** restart the server and the bridge. The bridge reads `certs\ca.pem` only when it starts.

## Database

```powershell
.\.venv\Scripts\alembic.exe upgrade head     # create / update the schema
.\.venv\Scripts\python.exe seed.py           # 5 demo patients (1001–1005), 5 readings + 1 ECG batch each
```

`seed.py` is safe to rerun. It never changes existing patients and creates no device credentials.

## Device credentials

```powershell
.\.venv\Scripts\python.exe cli.py device create --name "Ambulance 1"   # prints CLIENT_ID and CLIENT_SECRET once
.\.venv\Scripts\python.exe cli.py device list
.\.venv\Scripts\python.exe cli.py device revoke dev_0123456789abcdef   # takes effect on the next request
```

- Only an argon2id hash of the secret is stored. If a secret is lost, create a new client and revoke the old one.
- A client can only write measurements and ECG data. Its token is refused (403) on every frontend route.
- The credentials go in `bridge\.env` on the PC. The ESP32 firmware never holds them.

## Run the backend

```powershell
scripts\run.ps1                    # https://localhost:8443 (127.0.0.1 only), API docs at /docs
scripts\run.ps1 -Port 9443         # another port
```

## Run the bridge

```powershell
Copy-Item bridge\.env.example bridge\.env
notepad bridge\.env                # set SERIAL_PORT (e.g. COM3), CLIENT_ID, CLIENT_SECRET
.\.venv\Scripts\python.exe -m bridge                          # real ESP32 on SERIAL_PORT

# test without hardware
$env:SERIAL_PORT = '-'; Get-Content readings.jsonl | .\.venv\Scripts\python.exe -m bridge; Remove-Item Env:SERIAL_PORT
```

The ESP32's COM port is listed in Device Manager → Ports (COM & LPT). Close the Arduino Serial Monitor first: only one program can open the port.

The ESP32 writes one JSON object per line. The `type` field decides where each line goes:

```json
{"type":"measurement","patient_id":1001,"new_patient":false,"seq":1204,"t":36.6,"ax":0.12,"ay":-0.05,"az":9.78,"fall":0,"hr":72,"spo2":97,"ecg_lo":0,"ch":11,"rate":200,"rssi":-58,"status":"normal","confidence":0.93}
{"type":"ecg","patient_id":1001,"sample_rate":250,"samples":[2048,2051,2110]}
```

What the bridge does:

- **Tokens:** it caches the token and fetches a new one before it expires.
- **Backend down:** readings wait in an in-memory queue of up to 1000, and the bridge retries with backoff.
- **Rejected readings:** a reading the server rejects (409 or 422) is logged and dropped.
- **USB unplugged:** it reopens the port when the cable comes back.
- **Duplicates:** each reading carries an `Idempotency-Key`, so a retry never saves it twice.

## API

| Method | Path | Who | Notes |
|---|---|---|---|
| POST | `/api/v1/auth/token` | bridge | Client credentials, as a form body or HTTP Basic. Returns a 15-minute JWT. |
| POST | `/api/v1/device/measurements` | bridge | 201 when saved. 200 when a replayed `Idempotency-Key` is already saved. 409 when `new_patient=true` but the id exists. 422 on invalid input (e.g. temperature -127 or 85.0). |
| POST | `/api/v1/device/ecg` | bridge | Unknown patients are auto-created. Samples must be 0–4095. |
| GET | `/api/v1/patients?limit=&offset=` | frontend | `{id, name, age, status}`. Sorted emergency first, then newest activity. |
| GET | `/api/v1/patients/{id}?limit=&offset=` | frontend | Patient info, `current_measurement`, and paged `patient_history` (newest first, without the current reading). |
| PATCH | `/api/v1/patients/{id}` | frontend | `name`, `age`, `weight`, `height`. Fields you leave out are unchanged; `null` clears a field. |
| GET | `/api/v1/patients/{id}/ecg?limit=&offset=` | frontend | ECG batches, newest first. |
| WS | `/ws/patients/{id}` | frontend | Sends the current reading on connect, then every new one. |

Paging works the same everywhere: `limit` defaults to 20 and can be at most 100.

Quick check from PowerShell (Windows `curl.exe` needs `--ssl-no-revoke` with the local CA):

```powershell
curl.exe --ssl-no-revoke --cacert certs\ca.pem https://localhost:8443/api/v1/patients
```

## Postman

The collections are in [postman/](postman/):

- **`ESP-Bridge.postman_collection.json`:**
  - The token request saves `access_token` for the other requests.
  - Measurements: normal, at_risk, emergency, new patient (201), duplicate new patient (409), temperature -127 (422), hr/spo2 null (201), no token (401), and a device calling GET (403).
  - One ECG batch.
- **`Frontend.postman_collection.json`:**
  - Patients: list, details, and PATCH.
  - ECG.
  - Live: a fallback request, plus steps for making the WebSocket request. Postman can't store WebSocket requests in a collection file.
  - Saved examples for 200, 404, and 422 on a bad PATCH.

To use them:

1. Import both collections and `local.example.postman_environment.json`.
2. Copy the example to `local.postman_environment.json` (git-ignored) and fill in `client_id` and `client_secret` (create a client with `cli.py device create --name "Postman"`).
3. If you use the openssl fallback certificate, add `certs\ca.pem` in Postman under Settings → Certificates → CA certificates.
4. Run **ESP / Bridge first**, then **Frontend**.

From the command line:

```powershell
npx newman run postman/ESP-Bridge.postman_collection.json -e postman/local.postman_environment.json --ssl-extra-ca-certs certs/ca.pem
npx newman run postman/Frontend.postman_collection.json   -e postman/local.postman_environment.json --ssl-extra-ca-certs certs/ca.pem
```

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

The tests run against their own temporary database, built with the real migrations and `seed.py`. They cover:

- **Validation:** schema rules.
- **Service rules:** tested against in-memory fakes of the repository interfaces.
- **Auth:** the token endpoint and the scope matrix.
- **Device ingest and frontend endpoints:** including SQL query counts.
- **WebSocket:** broadcast behaviour.
- **Bridge:** parsing, retries and dropping.
- **Database:** migrations, constraints and the seed script.

## Project layout

```
app/
  main.py          app factory: routers, CORS, error handlers, 256 KB body limit
  core/            settings, security (argon2id, JWT), error handlers, rate limiter
  db/              async engine + SQLite pragmas, UTC datetime type
  models/          patients, measurements, ecg_batches, device_clients
  schemas/         Pydantic input / output models
  repositories/    SQL only, behind small Protocols
  services/        business rules (ingest, auth, patients)
  realtime/        WebSocket connection manager
  api/routers/     auth, device, patients, ws (HTTP only)
bridge/            serial → HTTPS forwarder (own requirements and .env)
migrations/        Alembic (0001 schema, 0002 idempotency key)
scripts/           run.ps1, gen-cert.ps1 (Windows); run.sh, gen-cert.sh (Linux)
postman/           collections + example environment
docs/              guides and phase records (PDF); HTML sources in docs/src/
tests/             pytest suite
cli.py  seed.py
```

## Security notes

- **Binding:** the backend listens on 127.0.0.1 only, over TLS.
- **Device tokens:** HS256, pinned on verify, and they expire after 15 minutes. Revocation is checked on every request.
- **Secrets:** they are never logged. Keep `.env`, `bridge\.env`, `data\` and `certs\` private: keep the project inside your Windows user folder, and git ignores them.
- **Frontend routes are open, by design.** Any program on the same PC can read them. The WebSocket also checks the browser's Origin against `CORS_ORIGINS`, so other websites can't read live data.
- **Request limits:**

  | Limit | Value |
  |---|---|
  | Request body | 256 KB |
  | WebSocket message | 64 KB |
  | Token requests | 10 per 10 s |
  | Page size | 100 |

## Troubleshooting

| Symptom | Fix |
|---|---|
| "running scripts is disabled on this system" | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| `RuntimeError: JWT_SECRET must be set` | Add `JWT_SECRET` to `.env` (see Setup). |
| Bridge: `serial COM3 unavailable` | Wrong COM port, missing USB driver (CH340 / CP210x), or another program (Arduino Serial Monitor) has the port open. |
| Bridge: `CERTIFICATE_VERIFY_FAILED` | `CA_FILE` must point to the CA that signed the current cert. After running `gen-cert.ps1`, restart the bridge. |
| Bridge: `backend rejected CLIENT_ID / CLIENT_SECRET` | The client was revoked or the secret is wrong. Create a new one with `cli.py device create`. |
| Browser: certificate warning | Install mkcert, run `scripts\gen-cert.ps1`, then restart the server and the browser. |
| `curl.exe`: "revocation status is unknown" | Add `--ssl-no-revoke`. |
| WebSocket refused with 403 | The page's origin is missing from `CORS_ORIGINS`, or a device token was sent. |
| Port 8443 already in use | Another server is already on 8443. Stop it, or use `scripts\run.ps1 -Port 9443` and set `API_BASE_URL` in `bridge\.env` to match. |
