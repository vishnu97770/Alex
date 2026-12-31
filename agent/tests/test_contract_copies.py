"""agent/contracts holds copies of the contracts the agent reads at runtime: LiveKit Cloud builds only agent/."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "contracts"
LOCAL = Path(__file__).resolve().parents[1] / "contracts"


@pytest.mark.parametrize("name", ["call-summary.schema.json", "summary_prompt.txt"])
def test_copy_matches_the_contract(name: str) -> None:
    assert (LOCAL / name).read_bytes() == (ROOT / name).read_bytes(), "run `make contracts` from the repo root"
