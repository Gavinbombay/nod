"""Read-only Tier 1 / Tier 2 update watchdog metadata."""

from __future__ import annotations

from typing import Any


def get_updates_summary() -> dict[str, Any]:
    return {
        "ok": True,
        "tier1": [],
        "tier2": [],
        "status": "idle",
    }
