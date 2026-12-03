"""Migrations, database constraints and the seed script."""

import asyncio
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

import seed
from app.db.session import SessionLocal

ROOT = Path(__file__).resolve().parents[1]


def run(client, fn):
    return client.portal.call(fn)


def test_pragmas(client) -> None:
    async def q():
        async with SessionLocal() as s:
            return [(await s.execute(text(f"PRAGMA {p}"))).scalar() for p in ("foreign_keys", "journal_mode", "busy_timeout")]
    assert run(client, q) == [1, "wal", 5000]


def test_models_match_migrations(client) -> None:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    command.check(cfg)  # raises if autogenerate would produce any operation


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO measurements (patient_id,t,ax,ay,az,fall,ecg_lo,status,confidence,seq,ch,rate,rssi,received_at)"
        " VALUES (1001,-127,0,0,0,0,0,'normal',1,1,1,1,1,'2026-01-01')",
        "INSERT INTO measurements (patient_id,t,ax,ay,az,fall,ecg_lo,status,confidence,seq,ch,rate,rssi,received_at)"
        " VALUES (1001,36,0,0,0,0,0,'bad',1,1,1,1,1,'2026-01-01')",
        "INSERT INTO measurements (patient_id,t,ax,ay,az,fall,ecg_lo,status,confidence,seq,ch,rate,rssi,received_at)"
        " VALUES (1001,36,0,0,0,2,0,'normal',1,1,1,1,1,'2026-01-01')",
        "INSERT INTO measurements (patient_id,t,ax,ay,az,fall,ecg_lo,status,confidence,seq,ch,rate,rssi,received_at)"
        " VALUES (424242,36,0,0,0,0,0,'normal',1,1,1,1,1,'2026-01-01')",
    ],
    ids=["temp-sensor-error", "bad-status", "fall-not-bit", "unknown-patient-fk"],
)
def test_database_constraints(client, sql) -> None:
    async def q():
        async with SessionLocal() as s:
            try:
                await s.execute(text(sql))
            finally:
                await s.rollback()
    with pytest.raises(IntegrityError):
        run(client, q)


def test_seed_counts_and_idempotent(client, capsys) -> None:
    async def counts():
        async with SessionLocal() as s:
            out = {}
            for t in ("measurements", "ecg_batches"):
                out[t] = (await s.execute(text(f"SELECT count(*) FROM {t} WHERE patient_id BETWEEN 1001 AND 1005"))).scalar()
            out["patients"] = (await s.execute(text("SELECT count(*) FROM patients WHERE id BETWEEN 1001 AND 1005"))).scalar()
            out["device_clients_by_seed"] = (await s.execute(text("SELECT count(*) FROM device_clients WHERE name != 'pytest'"))).scalar()
            return out

    seeded_writes = run(client, counts)  # other tests may have added rows to 1001-1005
    run(client, seed.seed_all)
    assert "already seeded" in capsys.readouterr().out
    after = run(client, counts)
    assert after == seeded_writes
    assert after["patients"] == 5 and after["ecg_batches"] >= 5 and after["device_clients_by_seed"] == 0
