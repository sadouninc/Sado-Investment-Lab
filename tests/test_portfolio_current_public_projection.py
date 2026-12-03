"""Pin the public snapshot to the approved cash-only field set."""

import json
from pathlib import Path


def test_current_snapshot_is_cash_only_and_uses_public_fields():
    root = Path(__file__).resolve().parents[1]
    snapshot = json.loads((root / "data/portfolio/current.json").read_text(encoding="utf-8"))
    fields = {"security_code", "security_name", "position_type", "account_type", "quantity"}
    assert snapshot["positions"]
    for position in snapshot["positions"]:
        assert set(position) == fields
        assert position["position_type"] == "cash"
        assert type(position["quantity"]) is int and position["quantity"] > 0
