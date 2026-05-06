from pydantic import BaseModel, Field


class PatientCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    phone: str = Field(min_length=7, max_length=20)
    email: str | None = None


class AppointmentCreate(BaseModel):
    patient_id: int
    doctor_id: int
    scheduled_time: str
    appointment_type: str = "SCHEDULED"
    notes: str | None = None


class AppointmentAction(BaseModel):
    appointment_id: int


class RescheduleRequest(BaseModel):
    appointment_id: int
    scheduled_time: str


class AvailabilityCreate(BaseModel):
    doctor_id: int
    break_start_time: str | None = None
    break_duration: int = Field(default=15, ge=1, le=480)
    reason: str | None = None
