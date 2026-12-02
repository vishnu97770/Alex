"""Several people calling at once: a call that does not fit in memory is refused, never one already in progress killed.

On 2 Dec 2026 a second call on the 1 GB agent host pushed it over its memory limit; the kernel killed a live call
process (exit code -9) and the caller heard the agent stop answering, then the call dropped."""

import math
from types import SimpleNamespace

import pytest
from livekit.agents import AgentSession
from livekit.agents.worker import ServerEnvOption

from voice_agent import capacity, worker
from voice_agent.session_factory import speak

MB = 1024 * 1024


def cgroup_v2(tmp_path, *, limit, current, inactive=0):
    (tmp_path / "memory.max").write_text(f"{limit}\n")
    (tmp_path / "memory.current").write_text(f"{current}\n")
    (tmp_path / "memory.stat").write_text(f"anon 1\ninactive_file {inactive}\nactive_file 5\n")
    return tmp_path


def test_reads_the_containers_memory_leaving_out_cache_the_kernel_can_drop(tmp_path):
    root = cgroup_v2(tmp_path, limit=1000 * MB, current=700 * MB, inactive=100 * MB)
    assert capacity.container_memory(root) == (600 * MB, 1000 * MB)


def test_reads_cgroup_v1_too(tmp_path):
    v1 = tmp_path / "memory"
    v1.mkdir()
    (v1 / "memory.limit_in_bytes").write_text(f"{1000 * MB}\n")
    (v1 / "memory.usage_in_bytes").write_text(f"{500 * MB}\n")
    (v1 / "memory.stat").write_text(f"total_inactive_file {50 * MB}\n")
    assert capacity.container_memory(tmp_path) == (450 * MB, 1000 * MB)


@pytest.mark.parametrize("limit", ["max", str(1 << 62)])
def test_no_memory_limit_means_memory_does_not_limit_calls(tmp_path, limit):
    (tmp_path / "memory.max").write_text(limit)
    (tmp_path / "memory.current").write_text(str(500 * MB))
    assert capacity.container_memory(tmp_path) is None and capacity.memory_load(tmp_path) is None


def test_no_cgroup_at_all_is_not_an_error(tmp_path):
    assert capacity.memory_load(tmp_path / "missing") is None


def test_one_call_in_progress_leaves_room_for_another_but_not_two(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_CALL_MEMORY_MB", raising=False)
    one_call = capacity.memory_load(cgroup_v2(tmp_path, limit=1024 * MB, current=530 * MB))
    two_calls = capacity.memory_load(cgroup_v2(tmp_path, limit=1024 * MB, current=830 * MB))
    assert one_call < capacity.MEMORY_SHARE <= two_calls


def test_the_memory_a_call_needs_can_be_set(monkeypatch):
    monkeypatch.setenv("AGENT_CALL_MEMORY_MB", "200")
    assert capacity.call_memory_bytes() == 200 * MB


@pytest.fixture
def cpu(monkeypatch):
    from livekit.agents.worker import _DefaultLoadCalc

    monkeypatch.setattr(_DefaultLoadCalc, "get_load", classmethod(lambda cls, server: 0.2))


BUSY = SimpleNamespace(active_jobs=["a call"])
IDLE = SimpleNamespace(active_jobs=[])


def test_a_call_is_refused_while_another_is_in_progress_only_when_it_would_not_fit(cpu, monkeypatch):
    threshold = ServerEnvOption.getvalue(capacity.LOAD_THRESHOLD, devmode=False)
    monkeypatch.setattr(capacity, "memory_load", lambda: 0.95)  # over MEMORY_SHARE with one more call
    assert capacity.worker_load(BUSY) >= threshold
    monkeypatch.setattr(capacity, "memory_load", lambda: 0.80)  # fits
    assert capacity.worker_load(BUSY) < threshold


def test_the_first_call_is_always_taken_whatever_memory_reads(cpu, monkeypatch):
    """One call is known to fit; a misread limit must never leave the agent refusing every call."""
    monkeypatch.setattr(capacity, "memory_load", lambda: 5.0)
    assert capacity.worker_load(IDLE) == 0.2


def test_cpu_alone_decides_when_memory_cannot_be_read(cpu, monkeypatch):
    monkeypatch.setattr(capacity, "memory_load", lambda: None)  # no limit to read: CPU only, as before
    assert capacity.worker_load(BUSY) == 0.2

    def broken():
        raise ValueError("unreadable")

    monkeypatch.setattr(capacity, "memory_load", broken)
    assert capacity.worker_load(BUSY) == 0.2


def test_the_worker_reports_memory_and_keeps_the_frameworks_threshold():
    opts = worker.worker_options()
    assert opts.load_fnc is capacity.worker_load
    assert ServerEnvOption.getvalue(opts.load_threshold, devmode=False) == 0.7  # the framework's CPU limit, unchanged
    assert math.isinf(ServerEnvOption.getvalue(opts.load_threshold, devmode=True))


async def test_speaking_after_the_caller_hung_up_does_not_crash_the_call():
    """The caller left before the greeting: say() raised and the job crashed without saving the call's summary."""
    session = AgentSession()  # never started, so it refuses to speak like a closing session does
    speak(session, "Hello")

    class Closing:  # the pipeline (TTS) path, as in production
        tts = object()

        def say(self, *a, **k):
            raise RuntimeError("AgentSession is closing, cannot use say()")

    speak(Closing(), "Hello")
