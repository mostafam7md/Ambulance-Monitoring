class PatientConflictError(Exception):
    """new_patient=true but the patient id already exists → 409."""

    def __init__(self, patient_id: int) -> None:
        super().__init__(f"patient {patient_id} already exists")
        self.patient_id = patient_id


class PatientNotFoundError(Exception):
    """Frontend asked for a patient id that does not exist → 404."""

    def __init__(self, patient_id: int) -> None:
        super().__init__(f"patient {patient_id} not found")
        self.patient_id = patient_id


class InvalidClientError(Exception):
    """Unknown client, wrong secret or revoked client at /auth/token → 401 invalid_client."""


class AuthError(Exception):
    """Missing / bad / expired token or revoked client on a device route → 401."""


class ScopeError(Exception):
    """Valid token without the needed scope → 403."""
