"""Bulk calling: parse and validate an uploaded CSV of patients. Nothing is stored and no call is placed here.

Columns are matched by name (case, spaces and punctuation ignored, common aliases accepted). Required: name and phone.
Optional: reason (an appointment reminder if left out), appointment date and time, doctor or department, clinic,
patient reference and notes. An appointment reminder needs the appointment date, and the reason "other" needs notes
saying why the clinic is calling. Dates are read day-first (05/11/2026 is the 5th of November), as is usual in India.
Every row is checked independently, so one bad row never hides the rest.
"""

import csv
import io
import re
from datetime import date, datetime
from typing import Any

from app.core.errors import AppError
from app.services.followup_prompt import (
    DATE_REQUIRED,
    DEFAULT_REASON,
    NOTES_REQUIRED,
    REASONS,
    clean,
    normalize_phone,
)

MAX_BYTES = 1024 * 1024
MAX_ROWS = 1000

# canonical field -> accepted header spellings (after normalisation: lowercase, non-alphanumerics removed)
ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("name", "patientname", "patient", "fullname", "personname"),
    "phone": (
        "phone",
        "phonenumber",
        "phoneno",
        "mobile",
        "mobilenumber",
        "mobileno",
        "mobilephone",
        "mobilephonenumber",
        "contact",
        "contactnumber",
        "contactno",
    ),
    "reason": ("reason", "reasonforcall", "callreason", "calltype", "purpose", "type"),
    "appointment_date": ("appointmentdate", "appointment", "apptdate", "date", "visitdate", "duedate"),
    "appointment_time": ("appointmenttime", "appttime", "time", "slot", "visittime"),
    "doctor": ("doctor", "doctorname", "physician", "consultant", "department", "dept", "speciality", "specialty"),
    "clinic": ("clinic", "clinicname", "hospital", "hospitalname", "practice", "centre", "center"),
    "patient_reference": (
        "patientreference",
        "patientid",
        "patientno",
        "patientnumber",
        "uhid",
        "mrn",
        "registrationnumber",
        "registrationno",
        "regno",
        "reference",
    ),
    "notes": ("notes", "note", "remarks", "remark", "comments", "comment", "instructions"),
}
REQUIRED = ("name", "phone")
LABELS = {"name": "Name", "phone": "Phone"}
_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%B-%Y")

# What a "reason" cell may say (normalised like headers) -> the reason code. The codes themselves are accepted too.
REASON_WORDS: dict[str, str] = {
    **{re.sub(r"[^a-z0-9]", "", code): code for code in REASONS},
    **{re.sub(r"[^a-z0-9]", "", label.lower()): code for code, (label, _) in REASONS.items()},
    "reminder": "appointment_reminder",
    "appointment": "appointment_reminder",
    "missed": "missed_appointment",
    "noshow": "missed_appointment",
    "followup": "post_visit_followup",
    "postvisit": "post_visit_followup",
    "postdischarge": "post_visit_followup",
    "discharge": "post_visit_followup",
    "results": "test_results",
    "testresult": "test_results",
    "labresults": "test_results",
    "reports": "test_results",
    "reportsready": "test_results",
    "refill": "medication_refill",
    "medicinerefill": "medication_refill",
    "prescription": "medication_refill",
    "prescriptionrefill": "medication_refill",
    "medication": "medication_refill",
    "checkup": "preventive_care",
    "checkupdue": "preventive_care",
    "vaccination": "preventive_care",
    "vaccine": "preventive_care",
    "screening": "preventive_care",
    "recall": "preventive_care",
}
_REASON_HELP = ", ".join(REASONS)


class BadCsv(AppError):
    status_code, code = 422, "bad_csv"


def _key(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", header.lower())


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")  # Excel's "CSV UTF-8" starts with a BOM
    except UnicodeDecodeError:
        return data.decode("cp1252")  # Excel's plain "CSV" on Windows


def parse_reason(raw: str) -> str:
    text = _key(raw)
    if not text:
        return DEFAULT_REASON
    if text in REASON_WORDS:
        return REASON_WORDS[text]
    raise ValueError(f"not a known reason; use one of: {_REASON_HELP}")


def parse_date(raw: str) -> date:
    text = " ".join(raw.split())
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError("must be a date such as 2026-11-05 or 05/11/2026 (day first)")


def parse_time(raw: str) -> str:
    """ "9:30", "09:30", "16:45", "4:45 pm", "4 PM", "4.45pm" -> "HH:MM" (24-hour)."""
    text = raw.strip().lower().replace(".", ":").replace(" ", "")
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?(am|pm)?", text)
    if m:
        h, mins, half = int(m.group(1)), int(m.group(2) or 0), m.group(3)
        if half and 1 <= h <= 12:
            h = h % 12 + (12 if half == "pm" else 0)
        elif half or m.group(2) is None:  # "13 pm", or a bare hour without am/pm, is ambiguous
            h = -1
        if 0 <= h <= 23 and 0 <= mins <= 59:
            return f"{h:02d}:{mins:02d}"
    raise ValueError("must be a time such as 09:30, 16:45 or 4:45 PM")


def _row(line: int, raw: dict[str, str], today: date) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    out: dict[str, Any] = {
        "line": line,
        "name": clean(raw.get("name", ""), 80),
        "phone": raw.get("phone", "").strip(),
        "reason": raw.get("reason", "").strip(),
        "appointment_date": raw.get("appointment_date", "").strip(),
        "appointment_time": raw.get("appointment_time", "").strip(),
        "doctor": clean(raw.get("doctor", ""), 80),
        "clinic": clean(raw.get("clinic", ""), 80),
        "patient_reference": clean(raw.get("patient_reference", ""), 40),
        "notes": clean(raw.get("notes", ""), 300),
    }
    for f in REQUIRED:
        if not out[f]:
            errors.append(f"{LABELS[f]} is missing")
    if out["name"] and len(out["name"]) < 2:
        errors.append("Name is too short")
    if out["phone"]:
        try:
            out["phone"] = normalize_phone(out["phone"])
        except ValueError as e:
            errors.append(f"Phone: {e}")
    try:
        out["reason"] = parse_reason(out["reason"])
    except ValueError as e:
        errors.append(f"Reason: {e}")
    when: date | None = None
    if out["appointment_date"]:
        try:
            when = parse_date(out["appointment_date"])
            out["appointment_date"] = when.isoformat()
        except ValueError as e:
            errors.append(f"Appointment date: {e}")
    elif out["reason"] in DATE_REQUIRED:
        errors.append("Appointment date is missing (an appointment reminder needs it)")
    if out["appointment_time"]:
        try:
            out["appointment_time"] = parse_time(out["appointment_time"])
        except ValueError as e:
            errors.append(f"Appointment time: {e}")
        if not out["appointment_date"]:
            errors.append("Appointment time is given without an appointment date")
    if out["reason"] in NOTES_REQUIRED and not out["notes"]:
        errors.append('Notes are missing (the reason "other" needs notes saying why the clinic is calling)')
    if when is not None and out["reason"] in DATE_REQUIRED and when < today:
        warnings.append("The appointment date has already passed")
    out["errors"] = errors
    out["warnings"] = warnings
    out["valid"] = not errors
    return out


def parse_csv(data: bytes, today: date | None = None) -> dict[str, Any]:
    """`today` (default: the server's date) only decides the "already passed" warning."""
    today = today or date.today()
    if not data.strip():
        raise BadCsv("The file is empty.")
    text = _decode(data)
    try:
        dialect: Any = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    header = next(reader, None)
    if not header or not any(h.strip() for h in header):
        raise BadCsv("The first line must be a header row naming the columns.")

    columns: dict[str, int] = {}
    ignored: list[str] = []
    for i, h in enumerate(header):
        field = next((f for f, names in ALIASES.items() if _key(h) in names), None)
        if field is None or field in columns:
            if h.strip():
                ignored.append(h.strip())
            continue
        columns[field] = i
    missing = [LABELS[f] for f in REQUIRED if f not in columns]
    if missing:
        raise BadCsv(f"Missing required column(s): {', '.join(missing)}.")

    rows: list[dict[str, Any]] = []
    for cells in reader:
        if not any(c.strip() for c in cells):
            continue  # blank line
        if len(rows) >= MAX_ROWS:
            raise BadCsv(f"Too many rows: at most {MAX_ROWS} patients per file.")
        raw = {f: (cells[i] if i < len(cells) else "") for f, i in columns.items()}
        rows.append(_row(reader.line_num, raw, today))
    if not rows:
        raise BadCsv("The file has a header but no patient rows.")

    first_seen: dict[str, int] = {}
    for r in rows:
        if not r["valid"]:
            continue
        if r["phone"] in first_seen:
            r["warnings"].append(f"Same phone number as line {first_seen[r['phone']]}")
        else:
            first_seen[r["phone"]] = r["line"]

    valid = sum(1 for r in rows if r["valid"])
    return {
        "total": len(rows),
        "valid": valid,
        "invalid": len(rows) - valid,
        "columns": {f: header[i].strip() for f, i in columns.items()},
        "ignored_columns": ignored,
        "rows": rows,
    }
