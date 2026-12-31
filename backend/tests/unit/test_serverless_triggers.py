"""Without background loops (Vercel), requests and the scheduled /internal/cron/tick do the loops' work."""

from collections.abc import Iterator
from typing import Any

import pytest
from httpx import AsyncClient

from app.api.v1 import cron
from app.core.config import get_settings
from app.services import bulk_jobs_service
from tests.unit.test_bulk_jobs import _current, _event, _start
from tests.unit.test_phone_calls_api import dispatched, phone_on  # noqa: F401  (pytest fixtures)

CRON = {"Authorization": "Bearer test-cron-secret-0123456789"}


@pytest.fixture
def no_loops(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """As on Vercel: no background loops, and the cron endpoint switched on. Must come before `client`."""
    monkeypatch.setenv("BACKGROUND_LOOPS", "false")
    monkeypatch.setenv("CRON_SECRET", CRON["Authorization"].removeprefix("Bearer "))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def test_requests_move_the_bulk_queue_without_a_loop(
    phone_on: None,  # noqa: F811
    no_loops: None,
    client: AsyncClient,
    dispatched: list[dict[str, Any]],  # noqa: F811
) -> None:
    uid, job = await _start(client)
    assert len(dispatched) == 1  # starting the run placed the first call
    assert [i["status"] for i in job["items"]] == ["calling", "pending"]
    first = job["items"][0]["call_id"]

    await _event(client, first, "answered")
    assert len(dispatched) == 1  # only an ended call frees the agent
    await _event(client, first, "session_closed", reason="participant_disconnected")
    assert len(dispatched) == 2  # the end of the call placed the next one
    second = (await _current(client, uid))["items"][1]["call_id"]

    await _event(client, second, "dial_failed", reason="busy", sip_status_code=486)
    cur = await _current(client, uid)
    assert cur["status"] == "done" and [i["result"] for i in cur["items"]] == ["answered", "busy"]
    assert len(dispatched) == 2


async def test_resume_and_polling_move_the_queue(
    phone_on: None,  # noqa: F811
    no_loops: None,
    client: AsyncClient,
    dispatched: list[dict[str, Any]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uid, job = await _start(client)
    url = f"/api/v1/users/{uid}/bulk-calls/{job['job_id']}"
    assert (await client.post(f"{url}/pause")).json()["status"] == "paused"
    first = job["items"][0]["call_id"]
    await _event(client, first, "session_closed", reason="hangup")
    assert len(dispatched) == 1  # paused: the end of the call places nothing

    ticks: list[str] = []
    real_tick = bulk_jobs_service.tick

    async def counting_tick(s: Any, settings: Any, now: Any = None) -> None:
        ticks.append("tick")
        await real_tick(s, settings, now)

    monkeypatch.setattr(bulk_jobs_service, "tick", counting_tick)
    await _current(client, uid)
    assert ticks == []  # polling a paused run doesn't tick
    assert (await client.post(f"{url}/resume")).json()["items"][1]["status"] == "calling"
    assert ticks == ["tick"] and len(dispatched) == 2
    await _current(client, uid)
    assert ticks == ["tick", "tick"]  # polling a running run does


async def test_with_loops_requests_leave_the_queue_to_the_loop(
    phone_on: None,  # noqa: F811
    client: AsyncClient,
    dispatched: list[dict[str, Any]],  # noqa: F811
) -> None:
    assert get_settings().background_loops  # the default off Vercel
    _, job = await _start(client)
    assert dispatched == [] and job["items"][0]["status"] == "pending"


async def test_cron_tick_needs_the_secret(client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CRON_SECRET", raising=False)
    get_settings.cache_clear()
    assert (await client.post("/internal/cron/tick", headers=CRON)).status_code == 404  # off without CRON_SECRET
    monkeypatch.setenv("CRON_SECRET", CRON["Authorization"].removeprefix("Bearer "))
    get_settings.cache_clear()
    assert (await client.post("/internal/cron/tick")).status_code == 401
    bad = {"Authorization": "Bearer wrong-secret-0123456789"}
    assert (await client.post("/internal/cron/tick", headers=bad)).status_code == 401
    internal = {"Authorization": "Bearer test-internal-token-123456"}  # the agent's token is not the cron secret
    assert (await client.post("/internal/cron/tick", headers=internal)).status_code == 401
    get_settings.cache_clear()


async def test_cron_tick_sweeps_with_a_language_model(
    no_loops: None, client: AsyncClient, fake_gen: Any, app_and_sm: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    get_settings.cache_clear()
    app, _ = app_and_sm
    app.dependency_overrides[cron.summary_generator] = lambda: fake_gen
    swept: list[Any] = []

    async def fake_sweep(s: Any, generator: Any, model: str) -> int:
        swept.append((generator, model))
        return 2

    monkeypatch.setattr(cron, "sweep_once", fake_sweep)
    r = await client.post("/internal/cron/tick", headers=CRON)
    assert r.status_code == 200 and r.json() == {"summarized": 2, "ok": True}
    assert swept == [(fake_gen, get_settings().gemini_text_model)]


async def test_cron_tick_places_a_waiting_call_without_a_language_model(
    phone_on: None,  # noqa: F811
    no_loops: None,
    client: AsyncClient,
    dispatched: list[dict[str, Any]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    get_settings.cache_clear()

    async def missed(s: Any, settings: Any) -> None:  # a trigger that never arrived
        return None

    monkeypatch.setattr(bulk_jobs_service, "nudge", missed)
    uid, _ = await _start(client)
    assert dispatched == []
    r = await client.post("/internal/cron/tick", headers=CRON)
    assert r.status_code == 200 and r.json() == {"summarized": 0, "ok": True}
    assert len(dispatched) == 1 and (await _current(client, uid))["items"][0]["status"] == "calling"


async def test_cron_tick_reports_failures(no_loops: None, client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken_tick(s: Any, settings: Any, now: Any = None) -> None:
        raise RuntimeError("database went away")

    monkeypatch.setattr(bulk_jobs_service, "tick", broken_tick)
    r = await client.post("/internal/cron/tick", headers=CRON)
    assert r.status_code == 500 and r.json()["ok"] is False
