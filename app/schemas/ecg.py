from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.schemas.common import DEVICE_INPUT_CONFIG, ORMModel, PatientId

EcgSample = Annotated[int, Field(ge=0, le=4095)]  # 12-bit ADC
MAX_SAMPLES_PER_BATCH = 10_000  # 40 s at 250 Hz; caps request size


class EcgBatchIn(BaseModel):
    """Body of POST /api/v1/device/ecg."""

    model_config = DEVICE_INPUT_CONFIG

    patient_id: PatientId
    sample_rate: Annotated[int, Field(gt=0, le=100_000)]
    samples: Annotated[list[EcgSample], Field(min_length=1, max_length=MAX_SAMPLES_PER_BATCH)]
    type: Literal["ecg"] | None = None  # bridge routing field, tolerated


class EcgBatchOut(ORMModel):
    id: int
    patient_id: int
    received_at: datetime
    sample_rate: int
    samples: list[int]


class EcgBatchCreated(ORMModel):
    """201 body of POST /device/ecg (no samples echoed back)."""

    id: int
    patient_id: int
    received_at: datetime
    sample_rate: int
