"""Test setup.

A fresh SQLite file per test session: migrated with Alembic (so the migrations are tested
too) and seeded with seed.py. One TestClient (one event loop) serves the whole session.
Tests that write data use their own patient ids (>= 8000) so seeded patients stay as seeded.
"""

import asyncio
import os
import secrets
import shutil
import tempfile
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="esp-tests-"))
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP / 'test.db'}"
os.environ["JWT_SECRET"] = secrets.token_urlsafe(48)
os.environ["CORS_ORIGINS"] = '["https://localhost:5173"]'

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import event  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

import seed  # noqa: E402
from app.api.routers import auth as auth_router  # noqa: E402
from app.core.config import DEVICE_SCOPES, get_settings  # noqa: E402
from app.core.security import hash_secret, issue_token, new_client_id, new_client_secret  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import DeviceClient  # noqa: E402
from app.repositories import SqlDeviceClientRepository  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

MEASUREMENT = {
    "patient_id": 1001, "new_patient": False, "seq": 1, "t": 36.6, "ax": 0.12, "ay": -0.05, "az": 9.78,
    "fall": 0, "hr": 72, "spo2": 97, "ecg_lo": 0, "ch": 11, "rate": 200, "rssi": -58,
    "status": "normal", "confidence": 0.93,
}


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(cfg, "head")
    asyncio.run(seed.main())  # disposes the engine afterwards, so no connection outlives this loop
    yield
    asyncio.run(engine.dispose())
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture(scope="session")
def client(database) -> Iterator[TestClient]:
    with TestClient(app, base_url="https://testserver") as c:
        yield c


@pytest.fixture(autouse=True)
def _reset_token_rate_limit() -> None:
    auth_router._token_limiter._events.clear()


@pytest.fixture(scope="session")
def make_device(client: TestClient) -> Callable[..., tuple[str, str]]:
    """Creates a device client in the DB; returns (client_id, secret)."""

    def _make(scopes: tuple[str, ...] = DEVICE_SCOPES) -> tuple[str, str]:
        cid, secret = new_client_id(), new_client_secret()

        async def _add() -> None:
            async with SessionLocal() as s, s.begin():
                await SqlDeviceClientRepository(s).add(DeviceClient(
                    client_id=cid, name="pytest", secret_hash=hash_secret(secret), scopes=" ".join(scopes),
                ))

        client.portal.call(_add)
        return cid, secret

    return _make


@pytest.fixture(scope="session")
def device(make_device) -> tuple[str, str]:
    return make_device()


@pytest.fixture
def device_headers(client: TestClient, device) -> dict[str, str]:
    cid, secret = device
    r = client.post("/api/v1/auth/token", data={"grant_type": "client_credentials", "client_id": cid, "client_secret": secret})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def token_for(client_id: str, scopes: list[str], ttl: timedelta = timedelta(minutes=5)) -> str:
    return issue_token(client_id, scopes, get_settings().require_jwt_secret(), ttl)[0]


_ids = iter(range(8000, 9000))


@pytest.fixture
def new_patient_id() -> int:
    """A patient id no other test uses."""
    return next(_ids)


class QueryCounter:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def __call__(self, conn, cursor, statement, *args) -> None:  # noqa: ANN001
        if not statement.lstrip().upper().startswith("PRAGMA"):
            self.statements.append(statement)

    @property
    def count(self) -> int:
        return len(self.statements)


@pytest.fixture
def count_queries() -> Iterator[QueryCounter]:
    counter = QueryCounter()
    event.listen(engine.sync_engine, "before_cursor_execute", counter)
    yield counter
    event.remove(engine.sync_engine, "before_cursor_execute", counter)
