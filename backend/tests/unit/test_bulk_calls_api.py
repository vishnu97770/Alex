from httpx import AsyncClient

from tests.unit.test_accounts_api import register

GOOD = (
    "Patient Name,Mobile Number,Reason,Appointment Date,Time,Department,Hospital,UHID,Extra\n"
    "Ravi Kumar,+91 98765-43210,Appointment reminder,05/11/2026,4:45 pm,Cardiology,Sunrise Hospital,U-1,x\n"
    "Asha Rao,9876500000,,2026-12-10,,,,,\n"
    "\n"
    "Bad Row,12345,loan,31/02/2026,25:00,,,,\n"
    "Dup Person,+919876543210,test results,,,,,,\n"
)
TODAY = "2026-12-05"


async def _preview(c: AsyncClient, uid: str, body: bytes) -> tuple[int, dict]:  # type: ignore[type-arg]
    r = await c.post(f"/api/v1/users/{uid}/bulk-calls/preview", content=body, headers={"content-type": "text/csv"})
    return r.status_code, r.json()


async def test_preview_validates_every_row(client: AsyncClient) -> None:
    u = await register(client)
    status, body = await _preview(client, u["uid"], GOOD.encode())
    assert status == 200, body
    assert (body["total"], body["valid"], body["invalid"]) == (4, 3, 1)
    assert body["columns"]["phone"] == "Mobile Number" and body["ignored_columns"] == ["Extra"]
    ravi, asha, bad, dup = body["rows"]
    assert ravi["valid"] and ravi["phone"] == "+919876543210" and ravi["reason"] == "appointment_reminder"
    assert ravi["appointment_date"] == "2026-11-05" and ravi["appointment_time"] == "16:45"
    assert (
        ravi["doctor"] == "Cardiology" and ravi["clinic"] == "Sunrise Hospital" and ravi["patient_reference"] == "U-1"
    )
    assert asha["valid"] and asha["reason"] == "appointment_reminder" and asha["clinic"] == ""  # the default reason
    assert not bad["valid"] and bad["line"] == 5 and len(bad["errors"]) == 4  # phone, reason, date, time
    assert dup["valid"] and dup["reason"] == "test_results" and dup["warnings"] == ["Same phone number as line 2"]


def test_rows_need_what_their_reason_needs() -> None:
    from datetime import date

    from app.services.bulk_csv_service import parse_csv, parse_time

    csv = (
        "name,phone,reason,date,notes\n"
        "A Patient,+919876543210,reminder,,\n"  # a reminder needs its date
        "B Patient,+919876543211,other,,\n"  # "other" needs notes
        "C Patient,+919876543212,other,,Collect the X-ray film\n"
        "D Patient,+919876543213,missed,,\n"
        "E Patient,+919876543214,reminder,01/12/2026,\n"  # in the past: allowed, with a warning
    )
    rows = parse_csv(csv.encode(), today=date.fromisoformat(TODAY))["rows"]
    assert [r["valid"] for r in rows] == [False, False, True, True, True]
    assert rows[4]["warnings"] == ["The appointment date has already passed"]
    assert parse_time("12 am") == "00:00" and parse_time("12:30 PM") == "12:30" and parse_time("4.45pm") == "16:45"
    for bad in ("4", "13 pm", "24:00", "9:7"):
        try:
            parse_time(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


async def test_preview_rejects_unusable_files(client: AsyncClient) -> None:
    u = await register(client)
    assert (await _preview(client, u["uid"], b""))[0] == 422
    status, body = await _preview(client, u["uid"], b"name,reason\nRavi,reminder\n")
    assert status == 422 and "Phone" in body["error"]["message"]
    assert (await _preview(client, u["uid"], b"name,phone\n"))[0] == 422
    assert (await _preview(client, u["uid"], b"x" * (1024 * 1024 + 1)))[0] == 422


async def test_preview_handles_semicolons_bom_and_cp1252(client: AsyncClient) -> None:
    u = await register(client)
    semi = "\ufeffName;Phone;Reason;Date\nRené Doe;+33612345678;check-up;01.02.2027\n"
    status, body = await _preview(client, u["uid"], semi.encode("utf-8"))
    assert status == 200 and body["rows"][0]["name"] == "René Doe" and body["valid"] == 1
    assert body["rows"][0]["reason"] == "preventive_care"
    status, body = await _preview(client, u["uid"], semi.replace("\ufeff", "").encode("cp1252"))
    assert status == 200 and body["rows"][0]["name"] == "René Doe"


async def test_preview_is_scoped_and_csrf_protected(client: AsyncClient, other_client: AsyncClient) -> None:
    a = await register(client)
    await register(other_client, "bob@example.com", "Bob")
    assert (await _preview(other_client, a["uid"], GOOD.encode()))[0] == 403
    del client.headers["X-CSRF-Token"]
    assert (await _preview(client, a["uid"], GOOD.encode()))[0] == 403
