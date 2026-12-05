import uuid
from datetime import date, datetime

from sqlalchemy import Date, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedMixin, IdMixin, utcnow


class BulkJob(Base, IdMixin, CreatedMixin):
    """One bulk calling run: the valid rows of an uploaded CSV of patients, called one at a time by the user's agent."""

    __tablename__ = "bulk_jobs"
    uid: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.uid"), index=True)
    agent_aid: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.aid"))
    file_name: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(12), default="running")  # running | paused | cancelled | done
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class BulkJobItem(Base, IdMixin):
    """One patient of a bulk run. `phone` (full number) is kept only until their call ends.

    The table still has the loan-recovery columns (amount, currency, deadline, lender, loan_reference) from before
    migration 0009; they are nullable and no longer written."""

    __tablename__ = "bulk_job_items"
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bulk_jobs.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)  # calling order (the CSV's order)
    line: Mapped[int] = mapped_column(Integer)  # line in the CSV file
    name: Mapped[str] = mapped_column(String(80))
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    phone_last4: Mapped[str] = mapped_column(String(4))
    reason: Mapped[str] = mapped_column(String(30), default="appointment_reminder")  # a key of followup_prompt.REASONS
    appointment_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    appointment_time: Mapped[str] = mapped_column(String(5), default="")  # HH:MM, 24-hour
    doctor: Mapped[str] = mapped_column(String(80), default="")  # doctor or department
    clinic: Mapped[str] = mapped_column(String(80), default="")
    patient_reference: Mapped[str] = mapped_column(String(40), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | calling | done | skipped
    # done: answered | busy | no_answer | declined | invalid_number | dial_failed; skipped: cancelled | agent_gone
    result: Mapped[str | None] = mapped_column(String(30), nullable=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("calls.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
