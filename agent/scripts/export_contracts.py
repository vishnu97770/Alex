"""Export JSON Schemas to contracts/. Run from agent/: uv run python scripts/export_contracts.py"""

import json
from pathlib import Path

from voice_agent.profile.schema import AgentProfileSpec

out = Path(__file__).resolve().parents[2] / "contracts" / "agent-profile.schema.json"
out.write_text(json.dumps(AgentProfileSpec.model_json_schema(), indent=2, sort_keys=True) + "\n")
print("wrote", out)
