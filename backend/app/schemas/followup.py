from datetime import date
from typing import Literal, get_args

from pydantic import BaseModel, Field, field_validator, model_validator

from app.services.followup_prompt import (
    DATE_REQUIRED,
    NOTES_MAX,
    NOTES_REQUIRED,
    REASONS,
    TIME_RE,
    clean,
    normalize_phone,
)

Reason = Literal[
    "appointment_reminder",
    "missed_appointment",
    "post_visit_followup",
    "test_results",
    "medication_refill",
    "preventive_care",
    "other",
]
assert set(get_args(Reason)) == set(REASONS)  # the API accepts exactly the reasons the prompt knows


class PatientCallIn(BaseModel):
    """One patient for one call: who to call, why, and the appointment it is about. The clinic's free-text notes
    (`context`) carry anything else the agent should know, such as preparation instructions or what is due."""

    patient_name: str = Field(min_length=2, max_length=80)
    phone: str = Field(min_length=10, max_length=20)
    reason: Reason = "appointment_reminder"
    clinic: str = Field(default="", max_length=80)  # the clinic or hospital the agent calls for
    doctor: str = Field(default="", max_length=80)  # doctor or department
    appointment_date: date | None = None
    appointment_time: str = Field(default="", max_length=5)  # HH:MM, 24-hour
    context: str = Field(default="", max_length=NOTES_MAX)
    mode: Literal["web", "phone"] = "web"  # phone: the agent dials the patient's real number

    @field_validator("patient_name", "clinic", "doctor")
    @classmethod
    def _one_line(cls, v: str) -> str:
        v = clean(v, 80)
        if 0 < len(v) < 2:
            raise ValueError("too short")
        return v

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        return normalize_phone(v)

    @field_validator("appointment_time")
    @classmethod
    def _time(cls, v: str) -> str:
        v = v.strip()
        if v and not TIME_RE.match(v):
            raise ValueError("use a 24-hour time such as 09:30 or 16:45")
        return v

    @model_validator(mode="after")
    def _needs(self) -> "PatientCallIn":
        if len(self.patient_name) < 2:
            raise ValueError("enter the patient's name")
        if self.reason in DATE_REQUIRED and self.appointment_date is None:
            raise ValueError("an appointment reminder needs the appointment date")
        if self.appointment_time and self.appointment_date is None:
            raise ValueError("give the appointment date as well as the time")
        if self.reason in NOTES_REQUIRED and not self.context.strip():
            raise ValueError("describe in the call context why the clinic is calling")
        return self
