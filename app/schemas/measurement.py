from datetime import datetime
from typing import Literal

from pydantic import BaseModel, StrictBool, field_validator

from app.schemas.common import DEVICE_INPUT_CONFIG, Int64, ORMModel, PatientId

Status = Literal["normal", "at_risk", "emergency"]
Bit = Literal[0, 1]

# DS18B20 error codes: -127 = sensor disconnected, 85.0 = power-on reset value.
INVALID_TEMPERATURES = frozenset({-127.0, 85.0})


class _MeasurementValues(BaseModel):
    t: float
    ax: float
    ay: float
    az: float
    fall: Bit
    hr: Int64 | None
    spo2: Int64 | None
    ecg_lo: Bit
    status: Status
    confidence: float  # 0–1 by convention; no range check (Q17)
    seq: Int64
    ch: Int64
    rate: Int64
    rssi: Int64


class MeasurementIn(_MeasurementValues):
    """Body of POST /api/v1/device/measurements."""

    model_config = DEVICE_INPUT_CONFIG

    patient_id: PatientId
    new_patient: StrictBool
    type: Literal["measurement"] | None = None  # bridge routing field, tolerated

    @field_validator("t")
    @classmethod
    def reject_sensor_error_temperature(cls, v: float) -> float:
        if v in INVALID_TEMPERATURES:
            raise ValueError(f"temperature {v} is a sensor error code")
        return v


class MeasurementOut(_MeasurementValues, ORMModel):
    """Shape of current_measurement, history rows and WS messages."""

    id: int
    patient_id: int
    received_at: datetime
