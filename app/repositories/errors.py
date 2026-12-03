class PatientAlreadyExistsError(Exception):
    def __init__(self, patient_id: int) -> None:
        super().__init__(f"patient {patient_id} already exists")
        self.patient_id = patient_id
