import pytest
from pydantic import ValidationError

from app.schemas import EcgBatchIn, MeasurementIn, PatientUpdate
from tests.conftest import MEASUREMENT


def test_valid_measurement() -> None:
    m = MeasurementIn.model_validate(MEASUREMENT)
    assert m.patient_id == 1001 and m.new_patient is False


@pytest.mark.parametrize("override", [{"hr": None, "spo2": None}, {"type": "measurement"}, {"t": 41.9}])
def test_allowed_variants(override: dict) -> None:
    MeasurementIn.model_validate({**MEASUREMENT, **override})


@pytest.mark.parametrize(
    "override",
    [
        {"t": -127}, {"t": -127.0}, {"t": 85.0}, {"t": 85},            # sensor error codes
        {"fall": 2}, {"ecg_lo": -1},                                    # 0/1 only
        {"status": "critical"},                                         # three values only
        {"new_patient": "yes"}, {"new_patient": 1},                     # strict bool
        {"patient_id": 0}, {"patient_id": 2**64}, {"seq": 2**63},       # storage-safe ints
        {"t": float("nan")}, {"confidence": float("inf")},             # finite numbers only
        {"extra_field": 1}, {"type": "ecg"},                            # unknown field / wrong type tag
    ],
)
def test_rejected_measurements(override: dict) -> None:
    with pytest.raises(ValidationError):
        MeasurementIn.model_validate({**MEASUREMENT, **override})


def test_missing_field_rejected() -> None:
    body = dict(MEASUREMENT)
    del body["status"]
    with pytest.raises(ValidationError):
        MeasurementIn.model_validate(body)


@pytest.mark.parametrize("samples", [[], [4096], [-1], [1.5]])
def test_ecg_rejects(samples: list) -> None:
    with pytest.raises(ValidationError):
        EcgBatchIn.model_validate({"patient_id": 1, "sample_rate": 250, "samples": samples})


def test_ecg_bounds_ok() -> None:
    EcgBatchIn.model_validate({"patient_id": 1, "sample_rate": 250, "samples": [0, 2048, 4095]})


def test_patch_only_sent_fields() -> None:
    assert PatientUpdate.model_validate({"name": None}).model_dump(exclude_unset=True) == {"name": None}
    assert PatientUpdate.model_validate({}).model_dump(exclude_unset=True) == {}
