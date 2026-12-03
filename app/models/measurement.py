from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, Float, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import UTCDateTime, utcnow

if TYPE_CHECKING:
    from app.models.patient import Patient

STATUS_VALUES = ("normal", "at_risk", "emergency")


class Measurement(Base):
    __tablename__ = "measurements"
    __table_args__ = (
        CheckConstraint("status IN ('normal', 'at_risk', 'emergency')", name="status_valid"),
        CheckConstraint("fall IN (0, 1)", name="fall_bool"),
        CheckConstraint("ecg_lo IN (0, 1)", name="ecg_lo_bool"),
        CheckConstraint("t NOT IN (-127, 85.0)", name="t_not_sensor_error"),
        # SQLite walks this index backwards for "ORDER BY id DESC", so ASC serves both directions.
        Index("ix_measurements_patient_id_id", "patient_id", "id"),
        # AUTOINCREMENT: ids never reused, so "highest id" is always "newest".
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), nullable=False)

    t: Mapped[float] = mapped_column(Float, nullable=False)  # °C
    ax: Mapped[float] = mapped_column(Float, nullable=False)  # m/s²
    ay: Mapped[float] = mapped_column(Float, nullable=False)
    az: Mapped[float] = mapped_column(Float, nullable=False)
    fall: Mapped[int] = mapped_column(Integer, nullable=False)
    hr: Mapped[int | None] = mapped_column(Integer)  # bpm, null = no finger
    spo2: Mapped[int | None] = mapped_column(Integer)  # %, null = no finger
    ecg_lo: Mapped[int] = mapped_column(Integer, nullable=False)  # 1 = electrode off

    status: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)  # 0–1

    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    ch: Mapped[int] = mapped_column(Integer, nullable=False)
    rate: Mapped[int] = mapped_column(Integer, nullable=False)
    rssi: Mapped[int] = mapped_column(Integer, nullable=False)

    # Bridge-generated Idempotency-Key: a retry after a lost response returns the stored row.
    request_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)

    patient: Mapped[Patient] = relationship(back_populates="measurements", lazy="raise")
