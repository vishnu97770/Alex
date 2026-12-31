"""Scheduled work for hosts without background loops (Vercel). A Vercel Schedule POSTs /internal/cron/tick every
15 minutes with `Authorization: Bearer <CRON_SECRET>`; see vercel.json. Elsewhere the loops in main.py do this."""

import hmac
import logging

from fastapi import APIRouter, Depends, Header, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.agent_profiles import get_generator
from app.core.config import Settings, get_settings
from app.core.errors import NotFound, Unauthorized
from app.db.session import get_session
from app.services import bulk_jobs_service
from app.services.context_prompt_generator import JsonGenerator
from app.workers.sweeper import sweep_once

log = logging.getLogger("cron")
router = APIRouter(prefix="/internal/cron", tags=["internal"])


def require_cron_secret(authorization: str = Header(default=""), settings: Settings = Depends(get_settings)) -> None:
    if not settings.cron_secret:
        raise NotFound("Not found")  # switched off where CRON_SECRET isn't set
    if not hmac.compare_digest(authorization, f"Bearer {settings.cron_secret}"):
        raise Unauthorized("Invalid cron secret")


def summary_generator(settings: Settings = Depends(get_settings)) -> JsonGenerator | None:
    """None without GEMINI_API_KEY (get_generator would refuse): then the sweep is skipped and the queue still moves."""
    return get_generator() if settings.gemini_api_key else None


@router.post("/tick", dependencies=[Depends(require_cron_secret)])
async def cron_tick(
    response: Response,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    generator: JsonGenerator | None = Depends(summary_generator),
) -> dict[str, int | bool]:
    """Summarizes calls whose summary never arrived (what the sweeper loop does), then moves the bulk queue on: it
    notices calls that were lost and places a call that a missed trigger left waiting."""
    summarized, ok = 0, True
    if generator is not None:
        try:
            summarized = await sweep_once(session, generator, settings.gemini_text_model)
            await session.commit()
        except Exception:
            log.exception("sweep failed")
            await session.rollback()
            ok = False
    try:
        await bulk_jobs_service.tick(session, settings)
    except Exception:
        log.exception("bulk calling tick failed")
        await session.rollback()
        ok = False
    if not ok:
        response.status_code = 500  # shows as a failed run in the schedule's history
    return {"summarized": summarized, "ok": ok}
