from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import JSON, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import UTCDateTime, utcnow

if TYPE_CHECKING:
    from app.models.patient import Patient


class EcgBatch(Base):
    __tablename__ = "ecg_batches"
    __table_args__ = (
        Index("ix_ecg_batches_patient_id_id", "patient_id", "id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), nullable=False)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    # Bridge-generated Idempotency-Key: a retry after a lost response returns the stored row.
    request_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    sample_rate: Mapped[int] = mapped_column(Integer, nullable=False)  # Hz
    samples: Mapped[list[int]] = mapped_column(JSON, nullable=False)  # ints 0–4095

    patient: Mapped[Patient] = relationship(back_populates="ecg_batches", lazy="raise")
