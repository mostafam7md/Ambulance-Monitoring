from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import Int64, ORMModel, Page
from app.schemas.measurement import MeasurementOut, Status


class PatientListItem(BaseModel):
    id: int
    name: str | None
    age: int | None
    status: Status | None  # status of the latest measurement; null if none yet


class PatientInfo(ORMModel):
    id: int
    name: str | None
    age: int | None
    weight: float | None
    height: float | None
    created_at: datetime


class PatientDetail(PatientInfo):
    current_measurement: MeasurementOut | None
    patient_history: Page[MeasurementOut]  # newest → oldest, excludes current_measurement


class PatientUpdate(BaseModel):
    """PATCH body. Omitted fields stay unchanged; explicit null clears the field.

    Use `model_dump(exclude_unset=True)` to get only the fields the client sent.
    Type checks only (Q17); NaN / Infinity are rejected because SQLite cannot round-trip them.
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    name: Annotated[str, Field(max_length=200)] | None = None
    age: Int64 | None = None
    weight: float | None = None  # kg
    height: float | None = None  # cm
