"""Whether this agent host can take another call, judged by its memory as well as its CPU.

The framework measures load by CPU only. On the 1 GB Railway host memory runs out long before CPU does (one call used
~0.25 of 2 vCPU but ~300 MB of RAM), so a second caller was accepted, the container went over its limit and the kernel
killed a call process mid-conversation (exit code -9): the agent fell silent and the call dropped. Here a call is
only accepted alongside others if it is expected to fit; otherwise LiveKit is told the worker is full and the new
caller sees "The agent did not join the call" instead of someone else's call being cut off.
"""

import logging
import math
import os
from pathlib import Path
from typing import Any

from livekit.agents.worker import ServerEnvOption

log = logging.getLogger("capacity")

CGROUP_ROOT = Path("/sys/fs/cgroup")
# What one more call adds to the host's memory. Measured on Railway on 2 Dec 2026: one call took the agent container
# from 606 MB to 899 MB. AGENT_CALL_MEMORY_MB overrides it.
DEFAULT_CALL_MEMORY_MB = 300
# The framework's own threshold, unchanged: CPU is judged exactly as before. Dev mode keeps "never full".
LOAD_THRESHOLD = ServerEnvOption(dev_default=math.inf, prod_default=0.7)
# Another call is accepted while the memory in use plus that call stays under this share of the limit.
MEMORY_SHARE = 0.9
_NO_LIMIT = 1 << 60  # cgroup v1 reports "no limit" as a huge number


def _read_int(path: Path) -> int | None:
    try:
        raw = path.read_text().strip()
    except OSError:
        return None
    return int(raw) if raw.isdigit() else None


def _stat(path: Path, key: str) -> int:
    try:
        for line in path.read_text().splitlines():
            name, _, value = line.partition(" ")
            if name == key and value.strip().isdigit():
                return int(value)
    except OSError:
        pass
    return 0


def container_memory(root: Path = CGROUP_ROOT) -> tuple[int, int] | None:
    """(in use, limit) in bytes for this container, or None when it has no memory limit to read (e.g. macOS).
    "In use" leaves out page cache the kernel can drop (inactive files), as `docker stats` does."""
    if (root / "memory.max").exists():  # cgroup v2
        limit = _read_int(root / "memory.max")  # "max" (no limit) reads as None
        current = _read_int(root / "memory.current")
        inactive = _stat(root / "memory.stat", "inactive_file")
    else:  # cgroup v1
        v1 = root / "memory"
        limit = _read_int(v1 / "memory.limit_in_bytes")
        current = _read_int(v1 / "memory.usage_in_bytes")
        inactive = _stat(v1 / "memory.stat", "total_inactive_file")
    if not limit or limit >= _NO_LIMIT or current is None:
        return None
    return max(current - inactive, 0), limit


def call_memory_bytes() -> int:
    raw = os.environ.get("AGENT_CALL_MEMORY_MB", "").strip()
    return (int(raw) if raw else DEFAULT_CALL_MEMORY_MB) * 1024 * 1024


def memory_load(root: Path = CGROUP_ROOT) -> float | None:
    """The share of the memory limit that would be in use with one more call, or None without a limit."""
    mem = container_memory(root)
    if mem is None:
        return None
    used, limit = mem
    return (used + call_memory_bytes()) / limit


def worker_load(server: Any) -> float:
    """The worker's load for LiveKit: the higher of CPU (the framework's own measure) and memory.

    Memory only counts while a call is in progress, so the first call is always taken, as it always was: one call is
    known to fit, and a misread limit must never leave the agent refusing every call. Memory is scaled so that
    reaching MEMORY_SHARE of the limit reads as the load threshold; CPU keeps the framework's 0.7."""
    from livekit.agents.worker import _DefaultLoadCalc

    cpu = _DefaultLoadCalc.get_load(server)
    if not getattr(server, "active_jobs", None):
        return cpu
    try:
        mem = memory_load()
    except Exception:  # never let a monitoring read stop the worker from reporting
        log.exception("could not read the container's memory")
        mem = None
    if mem is None:
        return cpu
    threshold = ServerEnvOption.getvalue(LOAD_THRESHOLD, devmode=False)
    return max(cpu, mem * threshold / MEMORY_SHARE)
