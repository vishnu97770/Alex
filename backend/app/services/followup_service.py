import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import Conflict
from app.db.models import Agent, Call, CallLink, User
from app.schemas.followup import PatientCallIn
from app.services import agent_service, call_service, profile_service
from app.services.followup_prompt import PatientDetails, build_followup_prompt, opening_line


def profile_fields(agent: Agent, patient: PatientDetails | None) -> dict[str, object]:
    """What the worker reads from a call's profile: the agent's voice, the spoken opening and the call-ending
    conditions. Every call the agent places (individual or bulk) builds its profile here."""
    fields: dict[str, object] = {
        **agent_service.agent_fields(agent.name, agent.voice),
        "role_summary": "Patient follow-up call",
        "conversation_flow": {"opening": opening_line(agent.name, patient)},
    }
    if patient is not None:  # what the Dashboard lists for the call; only the last 4 digits of the phone are kept
        fields["patient"] = {
            "phone_last4": patient.phone[-4:],
            "reason": patient.reason,
            "appointment_date": patient.appointment_date.isoformat() if patient.appointment_date else None,
        }
    return fields


async def call_patient(
    s: AsyncSession,
    settings: Settings,
    user: User,
    agent: Agent,
    patient: PatientDetails,
    *,
    phone: bool,
) -> tuple[Call, str]:
    """The agent calls one patient. The patient's details live only in this call's own prompt snapshot (a profile
    nobody else uses); the call is linked to the agent so it shows as busy and is counted. `phone`: dial the
    patient's real number through the SIP trunk; otherwise the user talks to the agent in the browser."""
    _, version = await profile_service.create_detached(
        s,
        user.workspace_id,
        source="patient-followup-call",
        fields=profile_fields(agent, patient),
        prompt=build_followup_prompt(agent.name, patient, voice=agent.voice),
        model="patient-followup",
    )
    link = CallLink(call_id=uuid.uuid4(), uid=user.uid, agent_aid=agent.aid)
    if phone:
        return await call_service.create_phone_call(
            s, settings, user.workspace_id, version=version, link=link, dial_to=patient.phone
        )
    return await call_service.create_web_call(s, settings, user.workspace_id, None, version=version, link=link)


async def start_solo_call(s: AsyncSession, settings: Settings, user: User, body: PatientCallIn) -> tuple[Call, str]:
    """Individual call: one patient, called by the user's agent, in the browser or on the patient's phone."""
    agent = await agent_service.get_active(s, user.uid)
    if agent is None:
        raise Conflict("Create your agent before placing calls.")
    phone = body.mode == "phone"
    if phone:
        if not settings.phone_calls_enabled:
            raise Conflict("Phone calls are not set up yet.")
        if await agent_service.is_busy(s, agent):
            raise Conflict("Your agent is already on a call. Try again when it has ended.")
    patient = PatientDetails(
        name=body.patient_name,
        phone=body.phone,
        reason=body.reason,
        clinic=body.clinic,
        doctor=body.doctor,
        appointment_date=body.appointment_date,
        appointment_time=body.appointment_time,
        notes=body.context,
    )
    return await call_patient(s, settings, user, agent, patient, phone=phone)
