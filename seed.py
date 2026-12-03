"""Seed 5 demo patients, 5 readings each, plus one ECG batch each.

Idempotent and safe to rerun:
- an existing patient is left untouched (frontend edits are kept);
- readings / ECG are only added to a patient that has none yet.
Creates no device credentials.

Usage:  python seed.py
"""

import asyncio
import os
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SessionLocal, engine
from app.db.types import utcnow
from app.models import EcgBatch, Measurement, Patient
from app.repositories import SqlEcgRepository, SqlMeasurementRepository

READING_INTERVAL = timedelta(minutes=5)
ECG_SAMPLE_RATE = 250  # Hz → 250 samples = 1 second
ECG_BASELINE = 2048
CHANNELS = (1, 6, 11)
REST_ACCEL = (0.12, -0.05, 9.78)


@dataclass(frozen=True)
class Reading:
    t: float
    hr: int | None
    spo2: int | None
    status: str
    confidence: float
    fall: int = 0
    ecg_lo: int = 0
    accel: tuple[float, float, float] = REST_ACCEL


@dataclass(frozen=True)
class SeedPatient:
    id: int
    name: str
    age: int
    weight: float
    height: float
    readings: tuple[Reading, ...]  # oldest → newest


PATIENTS: tuple[SeedPatient, ...] = (
    SeedPatient(1001, "Maria Lopez", 58, 72, 165, (  # stable, one no-finger reading
        Reading(36.6, 72, 98, "normal", 0.95),
        Reading(36.7, 71, 97, "normal", 0.94),
        Reading(36.8, None, None, "normal", 0.88),
        Reading(36.7, 74, 98, "normal", 0.95),
        Reading(36.7, 73, 97, "normal", 0.96),
    )),
    SeedPatient(1002, "Tomas Berg", 34, 81, 180, (  # fever; electrode off on the latest reading
        Reading(37.2, 84, 97, "normal", 0.91),
        Reading(37.8, 90, 97, "normal", 0.82),
        Reading(38.4, 97, 96, "at_risk", 0.74),
        Reading(38.9, 104, 96, "at_risk", 0.81),
        Reading(39.2, 110, 95, "at_risk", 0.86, ecg_lo=1),
    )),
    SeedPatient(1003, "Aiko Tanaka", 71, 56, 152, (  # hypoxia
        Reading(36.9, 78, 97, "normal", 0.93),
        Reading(37.0, 86, 93, "at_risk", 0.77),
        Reading(37.0, 94, 89, "emergency", 0.84),
        Reading(37.1, 102, 85, "emergency", 0.91),
        Reading(37.1, 108, 82, "emergency", 0.95),
    )),
    SeedPatient(1004, "Ibrahim Yusuf", 46, 90, 178, (  # fall on reading 3
        Reading(36.8, 76, 98, "normal", 0.94),
        Reading(36.8, 78, 98, "normal", 0.93),
        Reading(36.9, 118, 96, "emergency", 0.97, fall=1, accel=(14.2, 6.1, 27.5)),
        Reading(36.9, 104, 97, "at_risk", 0.83),
        Reading(36.8, 96, 97, "at_risk", 0.79),
    )),
    SeedPatient(1005, "Priya Nair", 63, 64, 160, (  # tachycardia
        Reading(36.7, 76, 98, "normal", 0.95),
        Reading(36.7, 88, 98, "normal", 0.90),
        Reading(36.8, 98, 97, "normal", 0.78),
        Reading(36.8, 108, 97, "at_risk", 0.80),
        Reading(36.9, 116, 96, "at_risk", 0.87),
    )),
)


def synth_ecg(rng: random.Random, hr: int | None, flat: bool) -> list[int]:
    """1 s of 12-bit ECG: baseline 2048 plus Gaussian P-QRS-T waves at the given heart rate."""
    if flat:
        return [ECG_BASELINE] * ECG_SAMPLE_RATE
    period = 60.0 / (hr or 72)
    # (offset from R peak in s, amplitude in ADC counts, width in s)
    waves = ((-0.20, 90, 0.025), (-0.03, -70, 0.010), (0.0, 1100, 0.012), (0.03, -250, 0.012), (0.25, 200, 0.045))
    phase = rng.uniform(0, period)
    samples = []
    for i in range(ECG_SAMPLE_RATE):
        x = (i / ECG_SAMPLE_RATE + phase) % period - period / 2  # time from nearest R peak
        v = ECG_BASELINE + sum(a * math.exp(-(((x - o) / w) ** 2) / 2) for o, a, w in waves)
        v += rng.gauss(0, 8)
        samples.append(max(0, min(4095, round(v))))
    return samples


async def _count(session: AsyncSession, model: type[Measurement] | type[EcgBatch], patient_id: int) -> int:
    return int(await session.scalar(select(func.count()).select_from(model).where(model.patient_id == patient_id)) or 0)


async def seed_patient(session: AsyncSession, sp: SeedPatient, end: datetime) -> list[str]:
    done: list[str] = []
    rng = random.Random(sp.id)  # fixed seed → same data on every fresh DB

    if await session.get(Patient, sp.id) is None:
        session.add(Patient(id=sp.id, name=sp.name, age=sp.age, weight=sp.weight, height=sp.height,
                            created_at=end - READING_INTERVAL * len(sp.readings)))
        await session.flush()
        done.append("patient")

    if await _count(session, Measurement, sp.id) == 0:
        repo = SqlMeasurementRepository(session)
        n = len(sp.readings)
        for i, r in enumerate(sp.readings):
            ax, ay, az = r.accel
            await repo.add(Measurement(
                patient_id=sp.id, t=r.t, ax=ax, ay=ay, az=az, fall=r.fall, hr=r.hr, spo2=r.spo2,
                ecg_lo=r.ecg_lo, status=r.status, confidence=r.confidence,
                seq=1000 + i, ch=CHANNELS[i % len(CHANNELS)], rate=200, rssi=rng.randint(-68, -52),
                received_at=end - READING_INTERVAL * (n - 1 - i),
            ))
        done.append(f"{n} readings")

    if await _count(session, EcgBatch, sp.id) == 0:
        latest = sp.readings[-1]
        await SqlEcgRepository(session).add(EcgBatch(
            patient_id=sp.id, sample_rate=ECG_SAMPLE_RATE, received_at=end,
            samples=synth_ecg(rng, latest.hr, flat=latest.ecg_lo == 1),
        ))
        done.append("1 ECG batch")

    return done


async def seed_all() -> None:
    end = utcnow()
    async with SessionLocal() as session, session.begin():
        for sp in PATIENTS:
            done = await seed_patient(session, sp, end)
            print(f"{sp.id} {sp.name:<14} {'added ' + ', '.join(done) if done else 'already seeded'}")


async def main() -> None:
    os.umask(0o077)  # the DB holds patient data: owner-only
    await seed_all()
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
