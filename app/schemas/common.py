from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# Storage-safe integer types: SQLite INTEGER is 64-bit. These are type limits, not clinical
# range checks (Q17). Without them a value >= 2**63 overflows SQLite → 500 instead of 422.
Int64 = Annotated[int, Field(ge=-(2**63), le=2**63 - 1)]
PatientId = Annotated[int, Field(ge=1, le=2**63 - 1)]

# Device input: reject NaN / ±Infinity (JSON allows them; SQLite stores inf and reads it back as null).
DEVICE_INPUT_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)
